from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from sqlalchemy.exc import TimeoutError as SATimeoutError
from starlette.formparsers import MultiPartParser

from . import engine, jawi, llm, service, signatures
from .auth import find_client
from .config import get_settings
from .db import get_db, init_db
from .errors import ApiError, RequestTooLarge
from .routers import admin, ocr, session

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("ocr")
STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    get_settings()  # fail fast on bad configuration
    init_db()
    if not engine.available():
        log.error("the OCR engine did not load: readings will answer 503")
    try:  # the change log: an update made from the terminal is recorded here
        from . import system
        system.note_startup()
    except Exception:  # noqa: BLE001 - never a reason not to start
        log.warning("the change log could not be written", exc_info=True)
    service.start()
    yield
    service.stop()


app = FastAPI(title="GET OCR", version="1.0.0", lifespan=lifespan,
              description="Self-hosted text recognition for images and PDFs. "
                          "Send `X-API-Key` with every `/v1` call; create keys in the console at `/admin`.")

_origins = [o.strip() for o in get_settings().cors_origins.split(",") if o.strip()]
if _origins:
    app.add_middleware(CORSMiddleware, allow_origins=_origins, allow_methods=["*"], allow_headers=["*"])


def _upload_bytes(path: str) -> int:
    """The largest file a call takes: the service's limit, and for the authenticity check at least
    the 15 MB GET.ride sends."""
    from .authenticity import MIN_UPLOAD_MB
    limit = get_settings().max_upload_bytes
    return max(limit, MIN_UPLOAD_MB * 1024 * 1024) if path == "/v1/authenticity/check" else limit


class _BodySizeLimitMiddleware:
    """A hard ceiling on request-body bytes, independent of Content-Length, so an upload
    sent chunked cannot stream past the limit onto disk before read_input's own
    per-endpoint check runs. Raises RequestTooLarge, answered as 413."""

    def __init__(self, app):  # noqa: ANN001
        self.app = app

    async def __call__(self, scope, receive, send):  # noqa: ANN001
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = _upload_bytes(scope.get("path", "")) * 4 // 3 + 65536  # base64 JSON is a third larger
        total = 0

        async def rcv():
            nonlocal total
            message = await receive()
            if message.get("type") == "http.request":
                total += len(message.get("body", b""))
                if total > limit:
                    raise RequestTooLarge()
            return message

        await self.app(scope, rcv, send)


app.add_middleware(_BodySizeLimitMiddleware)
# A file sent in a form stays in memory, as one sent in JSON does: the form parser moves a part larger than
# this (1 MB as it comes) to a temporary file on disk, so it is set above the largest body the ceiling lets in.
MultiPartParser.spool_max_size = _upload_bytes("/v1/authenticity/check") * 4 // 3 + 65536 + 1


class _AdminStaysHome:
    """The service is published through a Cloudflare tunnel so other apps can call /v1. The console
    is for the owner: a request for /admin that came through the tunnel (Cloudflare marks every
    request it forwards) is answered as if there were nothing there, unless OCR_ADMIN_PUBLIC says
    the console is protected at Cloudflare and may be reached from outside."""

    def __init__(self, app):  # noqa: ANN001
        self.app = app

    async def __call__(self, scope, receive, send):  # noqa: ANN001
        if scope["type"] == "http" and scope.get("path", "").startswith("/admin") and not get_settings().admin_public:
            names = {name.lower() for name, _ in scope.get("headers") or []}
            if names & {b"cf-ray", b"cf-connecting-ip", b"cdn-loop"}:
                response = JSONResponse({"error": "not_found", "message": "Not Found"}, status_code=404)
                return await response(scope, receive, send)
        await self.app(scope, receive, send)


app.add_middleware(_AdminStaysHome)

app.include_router(ocr.router)
app.include_router(session.router)
app.include_router(admin.router)
app.include_router(admin.copies_router)


@app.exception_handler(ApiError)
async def _api_error(_: Request, exc: ApiError):
    return JSONResponse({"error": exc.code, "message": exc.message}, status_code=exc.status)


@app.exception_handler(SATimeoutError)
async def _db_busy(_: Request, __: SATimeoutError):
    # no database connection came free in time: the server is busy, not broken, and a later try may get through
    log.warning("busy: no database connection came free in time")
    return JSONResponse({"error": "busy", "message": "the server is busy; try again in a few seconds"},
                        status_code=503, headers={"Retry-After": "5"})


@app.exception_handler(RequestValidationError)
async def _validation_error(_: Request, exc: RequestValidationError):
    first = exc.errors()[0] if exc.errors() else {}
    where = ".".join(str(p) for p in first.get("loc", ())[1:])
    return JSONResponse({"error": "bad_request", "message": f"{where}: {first.get('msg', 'invalid')}".strip(": ")},
                        status_code=422)


@app.exception_handler(RequestTooLarge)
async def _too_large(_: Request, __: RequestTooLarge):
    return JSONResponse({"error": "too_large", "message": "the request body is larger than allowed"},
                        status_code=413)


@app.get("/health", tags=["system"])
def health(request: Request, db=Depends(get_db)):  # noqa: ANN001
    """No key needed. Send X-API-Key to also check that the key works (401 if not). `service` names this
    service: several run on one machine, each on its own port, and a script that waits for one of them can
    tell by it which one answered."""
    key = request.headers.get("x-api-key")
    if key is not None and find_client(db, key) is None:
        raise ApiError(401, "unauthorized", "invalid X-API-Key")
    ready = engine.available()
    # "extraction" is separate from status: plain reading works without the model server.
    body = {"service": "get.ocr", "status": "ok" if ready else "degraded", "engine": engine.NAME, "ocr": ready,
            "extraction": llm.ready(), "vision_reader": llm.vision_ready(),
            "vision": llm.vision_ready(get_settings().vlm2_model), "signatures": signatures.available(),
            "jawi": jawi.available(),
            "queue": service.queue_length()}
    try:
        import shutil
        body["disk_free_gb"] = round(shutil.disk_usage(get_settings().data_dir).free / 1e9, 1)
    except OSError:
        body["disk_free_gb"] = None
    last = service.last_backup()
    body["last_backup_at"] = last.isoformat() + "Z" if last else None
    if key is not None:
        body["key"] = "ok"
    return body


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/admin")


@app.get("/admin", include_in_schema=False)
def admin_ui():
    return FileResponse(STATIC / "admin.html", headers={
        "Cache-Control": "no-store",
        "X-Robots-Tag": "noindex",
        "Referrer-Policy": "no-referrer",
        "X-Frame-Options": "DENY",
        "Content-Security-Policy": "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; "
                                   "script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
    })
