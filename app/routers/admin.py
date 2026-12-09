"""The console's API: API clients, usage, and a test reading. Admin token only."""
from __future__ import annotations
from typing import Optional

import secrets

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from .. import copies, crypto, extract, service
from ..auth import new_api_key, require_admin
from ..config import get_settings, resolves_to_internal
from ..db import (AdminPassword, AdminTotp, AdminUser, ApiClient, Audit, AuthenticityCheck, DocumentRecord, Job, Route,
                  Usage, get_db)
from ..errors import ApiError
from .ocr import job_out, read_input

router = APIRouter(prefix="/admin/api", tags=["admin"], dependencies=[Depends(require_admin)])
# the copies of uploaded files kept for the owner: /admin/documents/{id}/copy and /admin/authenticity/{id}/copy
copies_router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])


class CreateClient(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    webhook_url: Optional[str] = Field(default=None, max_length=500)


class WebhookChange(BaseModel):
    webhook_url: Optional[str] = Field(default=None, max_length=500)


def _check_url(url: Optional[str]) -> Optional[str]:
    url = (url or "").strip() or None
    if url is None:
        return None
    if not url.lower().startswith(("https://", "http://")):
        raise ApiError(422, "bad_webhook_url", "the webhook URL must start with https:// or http://")
    if resolves_to_internal(url):
        raise ApiError(422, "bad_webhook_url",
                       "the webhook URL must be a public address, not localhost or a private or internal host")
    return url


def _client_out(c: ApiClient, usage: Optional[dict] = None) -> dict:
    u = usage or {}
    return {"id": c.id, "name": c.name, "key_prefix": c.key_prefix, "webhook_url": c.webhook_url, "active": c.active,
            "created_at": c.created_at.isoformat() + "Z", "requests": u.get("requests", 0), "pages": u.get("pages", 0),
            "last_used_at": u.get("last_used_at")}


def _audit(db: Session, request: Request, action: str, target: Optional[str] = None) -> None:
    origin = request.headers.get("cf-connecting-ip") or (request.client.host if request.client else None)
    who = getattr(request.state, "admin", "owner")
    db.add(Audit(action=action, target=((target or "") + f" (by {who})")[:160], origin=(origin or "")[:60] or None))


def _client(db: Session, cid: str) -> ApiClient:
    c = db.get(ApiClient, cid)
    if c is None:
        raise ApiError(404, "not_found", "client not found")
    return c


@router.post("/clients", status_code=201)
def create_client(body: CreateClient, request: Request, db: Session = Depends(get_db)):
    key = new_api_key()
    url = _check_url(body.webhook_url)
    secret = secrets.token_urlsafe(32) if url else None
    c = ApiClient(id="cli_" + secrets.token_hex(8), name=body.name.strip(), key_hash=crypto.sha256_hex(key),
                  key_prefix=key[:9], webhook_url=url, webhook_secret=secret.encode() if secret else None)
    db.add(c)
    _audit(db, request, "client.created", f"{c.id} {c.name}")
    db.flush()
    # The key and the webhook secret are shown this once; only a hash of the key is kept.
    return {**_client_out(c), "api_key": key, "webhook_secret": secret}


@router.get("/clients")
def list_clients(db: Session = Depends(get_db)):
    rows = db.execute(select(Usage.client_id, func.count(), func.coalesce(func.sum(Usage.pages), 0), func.max(Usage.at))
                      .group_by(Usage.client_id))
    usage = {cid: {"requests": n, "pages": pages, "last_used_at": last.isoformat() + "Z" if last else None}
             for cid, n, pages, last in rows}
    clients = db.scalars(select(ApiClient).order_by(ApiClient.created_at.desc()))
    return {"clients": [_client_out(c, usage.get(c.id)) for c in clients]}


@router.put("/clients/{cid}/webhook")
def set_webhook(cid: str, body: WebhookChange, request: Request, db: Session = Depends(get_db)):
    """Set or clear the webhook. Setting it makes a new signing secret, shown once."""
    c = _client(db, cid)
    url = _check_url(body.webhook_url)
    secret = secrets.token_urlsafe(32) if url else None
    c.webhook_url, c.webhook_secret = url, secret.encode() if secret else None
    _audit(db, request, "client.webhook_set" if url else "client.webhook_cleared", f"{c.id} {c.name}")
    return {**_client_out(c), "webhook_secret": secret}


@router.delete("/clients/{cid}", status_code=204)
def revoke_client(cid: str, request: Request, db: Session = Depends(get_db)):
    """The key stops working at once. Usage history is kept."""
    c = _client(db, cid)
    c.active = False
    _audit(db, request, "client.revoked", f"{c.id} {c.name}")
    return Response(status_code=204)


class RouteChange(BaseModel):
    routes: dict = Field(default_factory=dict)  # kind of document -> webhook URL


@router.put("/clients/{cid}/routes")
def set_routes(cid: str, body: RouteChange, request: Request, db: Session = Depends(get_db)):
    """Send finished jobs of some kinds of document to their own address, e.g. {"routes": {"invoice":
    "https://accounts.example.com/hook"}}. They are signed with the client's webhook secret, so set a
    webhook first. Sending {} clears them."""
    c = _client(db, cid)
    clean = {}
    for kind, url in body.routes.items():
        if kind not in extract.TYPES or kind in ("auto", "custom"):
            raise ApiError(422, "bad_type", f"'{kind}' is not a kind of document")
        clean[kind] = _check_url(str(url))
        if not clean[kind]:
            raise ApiError(422, "bad_webhook_url", "every route needs a URL")
    if clean and not c.webhook_secret:
        raise ApiError(422, "no_webhook", "set the client's webhook first: routes are signed with its secret")
    for old in db.scalars(select(Route).where(Route.client_id == c.id)).all():
        db.delete(old)
    db.add_all([Route(client_id=c.id, kind=k, url=u) for k, u in clean.items()])
    _audit(db, request, "client.routes_set", f"{c.id} {c.name}: {', '.join(sorted(clean)) or 'none'}")
    return {"id": c.id, "routes": clean}


@router.get("/clients/{cid}/routes")
def get_routes(cid: str, db: Session = Depends(get_db)):
    c = _client(db, cid)
    return {"id": c.id, "routes": {r.kind: r.url for r in db.scalars(select(Route).where(Route.client_id == c.id))}}


class NewUser(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    role: str = Field(default="viewer", pattern="^(admin|viewer)$")
    username: Optional[str] = Field(default=None, min_length=3, max_length=60, pattern=r"^[a-zA-Z0-9._-]+$")
    password: Optional[str] = Field(default=None, min_length=10, max_length=200)


class SetPassword(BaseModel):
    username: str = Field(min_length=3, max_length=60, pattern=r"^[a-zA-Z0-9._-]+$")
    password: str = Field(min_length=10, max_length=200)


@router.post("/users", status_code=201)
def create_user(body: NewUser, request: Request, db: Session = Depends(get_db)):
    """A console sign-in for another person. Their token is shown this once. Only the owner's token
    (OCR_ADMIN_TOKEN) may manage users. A viewer may look and try a document; an admin may also
    create and revoke clients."""
    if bool(body.username) != bool(body.password):
        raise ApiError(422, "bad_request", "a sign-in with a password needs both a username and a password (10+ characters)")
    username = body.username.lower() if body.username else None
    if username and db.get(AdminPassword, username) is not None:
        raise ApiError(409, "username_taken", "that username is in use")
    token = "oa_" + secrets.token_urlsafe(32)
    u = AdminUser(id="usr_" + secrets.token_hex(8), name=body.name.strip(), token_hash=crypto.sha256_hex(token),
                  role=body.role)
    db.add(u)
    if username:
        db.flush()
        from ..auth import hash_password
        db.add(AdminPassword(username=username, user_id=u.id, password_hash=hash_password(body.password)))
    _audit(db, request, "user.created", f"{u.id} {u.name} ({u.role})" + (f" as {username}" if username else ""))
    return {"id": u.id, "name": u.name, "role": u.role, "username": username, "token": token}


@router.put("/users/{uid}/password")
def set_user_password(uid: str, body: SetPassword, request: Request, db: Session = Depends(get_db)):
    """Give a console user a username and password, or replace them. The owner's token only."""
    from ..auth import hash_password
    u = db.get(AdminUser, uid)
    if u is None:
        raise ApiError(404, "not_found", "user not found")
    username = body.username.lower()
    taken = db.get(AdminPassword, username)
    if taken is not None and taken.user_id != uid:
        raise ApiError(409, "username_taken", "that username is in use")
    for old in db.scalars(select(AdminPassword).where(AdminPassword.user_id == uid)):
        db.delete(old)
    db.flush()
    db.add(AdminPassword(username=username, user_id=uid, password_hash=hash_password(body.password)))
    _audit(db, request, "user.password_set", f"{u.id} {u.name} as {username}")
    return {"id": u.id, "name": u.name, "username": username}


@router.get("/users")
def list_users(db: Session = Depends(get_db)):
    names = {p.user_id: p for p in db.scalars(select(AdminPassword))}
    two_step = {t.user_id for t in db.scalars(select(AdminTotp)) if t.confirmed}

    def one(u: AdminUser) -> dict:
        login = names.get(u.id)
        return {"id": u.id, "name": u.name, "role": u.role, "active": u.active, "created_at": u.created_at.isoformat() + "Z",
                "username": login.username if login else None, "two_step": u.id in two_step,
                "last_login_at": login.last_login_at.isoformat() + "Z" if login and login.last_login_at else None}
    return {"users": [one(u) for u in db.scalars(select(AdminUser).order_by(AdminUser.created_at.desc()))]}


@router.delete("/users/{uid}/2fa", status_code=204)
def reset_two_step(uid: str, request: Request, db: Session = Depends(get_db)):
    """Turn a user's two-step sign-in off, for someone who lost their phone. The owner's token only."""
    u = db.get(AdminUser, uid)
    if u is None:
        raise ApiError(404, "not_found", "user not found")
    second = db.get(AdminTotp, uid)
    if second is not None:
        db.delete(second)
        _audit(db, request, "user.two_step_reset", f"{u.id} {u.name}")
    return Response(status_code=204)


@router.delete("/users/{uid}", status_code=204)
def revoke_user(uid: str, request: Request, db: Session = Depends(get_db)):
    u = db.get(AdminUser, uid)
    if u is None:
        raise ApiError(404, "not_found", "user not found")
    u.active = False
    _audit(db, request, "user.revoked", f"{u.id} {u.name}")
    return Response(status_code=204)


@router.post("/searchable")
async def try_searchable(request: Request):
    """The console's searchable PDF of an uploaded scan. Not stored and not counted as usage."""
    from .. import searchable
    data, options, _ = await read_input(request)
    script = options.get("engine") if options.get("engine") in ("detect", "jawi", "arabic", "tamil", "thai") else None
    pdf, _ = await run_in_threadpool(searchable.build, data, options.get("pages"), get_settings().max_pages, script)
    return Response(pdf, media_type="application/pdf")


@router.get("/audit")
def audit(limit: int = 100, db: Session = Depends(get_db)):
    """What was done in the console, newest first."""
    rows = db.scalars(select(Audit).order_by(Audit.at.desc()).limit(max(1, min(limit, 500))))
    return {"events": [{"at": a.at.isoformat() + "Z", "action": a.action, "target": a.target, "origin": a.origin}
                       for a in rows]}


@router.get("/stats")
def stats(db: Session = Depends(get_db)):
    total, ok, pages, ms = db.execute(select(
        func.count(), func.coalesce(func.sum(case((Usage.ok, 1), else_=0)), 0),
        func.coalesce(func.sum(Usage.pages), 0), func.coalesce(func.sum(Usage.duration_ms), 0))).one()
    by_status = dict(db.execute(select(Job.status, func.count()).group_by(Job.status)).all())
    s = get_settings()
    return {"requests": total, "failed": total - ok, "pages": pages,
            "seconds_per_page": round(ms / 1000 / pages, 2) if pages else None,
            "jobs": by_status, "queue": service.queue_length(),
            "types": [{"type": t["type"], "label": t["label"]} for t in extract.catalogue()],
            "limits": {"max_upload_mb": s.max_upload_mb, "sync_max_pages": s.sync_max_pages, "max_pages": s.max_pages,
                       "retention_days": s.retention_days},
            "audit_copies": copies.summary(db)}  # how many files are kept and their size, never a name


@router.get("/jobs")
def list_jobs(limit: int = 100, db: Session = Depends(get_db)):
    """Recent jobs of every client: status and counts, never the text."""
    names = dict(db.execute(select(ApiClient.id, ApiClient.name)).all())
    jobs = db.scalars(select(Job).order_by(Job.created_at.desc()).limit(max(1, min(limit, 500))))
    return {"jobs": [{**job_out(j, with_result=False), "client": names.get(j.client_id)} for j in jobs]}


def _may_see_copies(request: Request) -> bool:
    # a copy is a person's document: the owner and admins only, not viewers
    return getattr(request.state, "role", None) in ("owner", "admin")  # no role known: no copies


def _copies_note() -> dict:
    return {"keep_days": copies.keep_days(), "ceiling_days": copies.CEILING_DAYS}


@router.get("/documents")
def list_documents(request: Request, limit: int = 100, db: Session = Depends(get_db)):
    """The documents read for every client, newest first, each named by its kind, and how many of
    each kind there have been. Never the text. `copy` says whether a copy of the file is kept
    ("kept", until `copy_until`), was lost ("gone": e.g. a restored backup, which never holds them) or none."""
    names = dict(db.execute(select(ApiClient.id, ApiClient.name)).all())
    rows = db.scalars(select(DocumentRecord).order_by(DocumentRecord.id.desc()).limit(max(1, min(limit, 500)))).all()
    counts = db.execute(select(DocumentRecord.document_type, func.count()).group_by(DocumentRecord.document_type)
                        .order_by(func.count().desc())).all()
    kept = copies.states(db, "document", [r.public_id for r in rows])
    none = {"copy": None, "copy_until": None}
    return {"documents": [{**service.document_out(r), "client": names.get(r.client_id), **kept.get(r.public_id, none)}
                          for r in rows],
            "by_type": [{"document_type": t, "document_label": extract.label(t) or "Not recognised", "count": n} for t, n in counts],
            "may_view_copies": _may_see_copies(request), "copies": _copies_note()}


@router.get("/authenticity")
def list_authenticity(request: Request, limit: int = 100, db: Session = Depends(get_db)):
    """The authenticity checks of every client, newest first: the status and reason codes, never the picture."""
    names = dict(db.execute(select(ApiClient.id, ApiClient.name)).all())
    rows = db.scalars(select(AuthenticityCheck).order_by(AuthenticityCheck.at.desc(), AuthenticityCheck.check_id)
                      .limit(max(1, min(limit, 500)))).all()
    kept = copies.states(db, "authenticity", [r.check_id for r in rows])
    none = {"copy": None, "copy_until": None}
    return {"checks": [{"id": r.check_id, "at": r.at.isoformat() + "Z", "client": names.get(r.client_id),
                        "document_type": r.document_type, "side": r.side, "status": r.status,
                        "reasons": [c for c in (r.reasons or "").split(",") if c], **kept.get(r.check_id, none)}
                       for r in rows],
            "may_view_copies": _may_see_copies(request), "copies": _copies_note()}


_EXTENSION = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "application/pdf": "pdf"}
_COPY_CSP = ("default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; object-src 'self'; "
             "base-uri 'none'; form-action 'none'; frame-ancestors 'self'")


def _copy_row(request: Request, db: Session, record_kind: str, record_id: str):  # noqa: ANN202
    if not _may_see_copies(request):
        raise ApiError(403, "forbidden", "only the owner or an admin may see the copy of a file")
    row = copies.copy_of(db, record_kind, record_id)
    if row is None:
        raise ApiError(404, "not_found", "no copy of this file is kept")
    return row


def _send_copy(request: Request, db: Session, record_kind: str, record_id: str) -> Response:
    row = _copy_row(request, db, record_kind, record_id)
    data = copies.load(row)
    if data is None:
        raise ApiError(410, "copy_gone", "the copy of this file is gone (a restored backup never holds them)")
    body, media, inline = copies.for_viewing(data, row.content_type)
    _audit(db, request, "copy.viewed", f"{record_kind} {record_id}")
    name = f"{record_id}.{_EXTENSION.get(media, 'bin')}"
    return Response(body, media_type=media, headers={
        "Cache-Control": "no-store",
        "Content-Disposition": f'{"inline" if inline else "attachment"}; filename="{name}"',
        "X-Content-Type-Options": "nosniff",
        # no script whatever the file holds; anything shown inline that is not a PDF is also sandboxed
        "Content-Security-Policy": _COPY_CSP + ("" if media == "application/pdf" else "; sandbox"),
        "Referrer-Policy": "no-referrer",
        "X-Robots-Tag": "noindex",
    })


def _destroy_copy(request: Request, db: Session, record_kind: str, record_id: str) -> Response:
    _copy_row(request, db, record_kind, record_id)  # the owner or an admin; viewers never get this far
    copies.forget(db, record_kind, [record_id])
    _audit(db, request, "copy.destroyed", f"{record_kind} {record_id}")
    return Response(status_code=204)


@copies_router.get("/documents/{record_id}/copy", include_in_schema=False)
def document_copy(record_id: str, request: Request, db: Session = Depends(get_db)):
    """The file behind a line of the record of documents read, as it was received (a HEIC photo as a JPEG)."""
    return _send_copy(request, db, "document", record_id)


@copies_router.get("/authenticity/{record_id}/copy", include_in_schema=False)
def authenticity_copy(record_id: str, request: Request, db: Session = Depends(get_db)):
    """The file behind an authenticity check."""
    return _send_copy(request, db, "authenticity", record_id)


@copies_router.delete("/documents/{record_id}/copy", status_code=204, include_in_schema=False)
def destroy_document_copy(record_id: str, request: Request, db: Session = Depends(get_db)):
    """Destroy the copy now, before its time is up. The line stays."""
    return _destroy_copy(request, db, "document", record_id)


@copies_router.delete("/authenticity/{record_id}/copy", status_code=204, include_in_schema=False)
def destroy_authenticity_copy(record_id: str, request: Request, db: Session = Depends(get_db)):
    return _destroy_copy(request, db, "authenticity", record_id)


@router.post("/try")
async def try_it(request: Request):
    """Read a file from the console. Not stored and not counted as usage."""
    data, options, _ = await read_input(request, model_option=False)
    if request.headers.get("content-type", "").lower().startswith("multipart/"):
        from .. import llm
        llm.use_model((await request.form()).get("model"))  # try another installed model for this one reading
    options["preview"] = True  # the review view shows the page as it was read
    # the console is the administrator's own: whole documents, as a job would take them
    return await run_in_threadpool(service.run, data, options, get_settings().max_pages)


# --- version, update from the console, change log ----------------------------------------------
def _may_update(request: Request) -> str:
    if getattr(request.state, "role", "owner") not in ("owner", "admin"):
        raise ApiError(403, "forbidden", "only the owner or an admin may check for and install updates")
    return getattr(request.state, "admin", "owner")


@router.get("/system")
def system_status(request: Request):
    """The running version and the changes waiting on the branch it follows."""
    from .. import system
    _may_update(request)
    try:
        return system.check()
    except Exception as exc:  # noqa: BLE001 - e.g. no network to fetch
        return {**system.version(), "updatable": False, "reason": str(exc)[:300], "waiting": []}


def _audit_after(db: Session, request: Request, action: str, detail: str) -> None:
    """A line of the activity log written after a long step (the connection was given back while it
    ran): a server too busy to give one again loses the line, never the step's own outcome."""
    try:
        _audit(db, request, action, detail)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        service.log.warning("a line of the activity log was not kept (%s): %s", action, type(exc).__name__)


@router.post("/system/update")
def system_update(request: Request, db: Session = Depends(get_db)):
    """Bring in the latest version, check that it starts (and go back if it does not), then restart."""
    from .. import system
    who = _may_update(request)
    try:
        out = system.update()
    except system.UpdateError as exc:
        system.record({"status": "failed", "how": "console", "by": who, "from": system.version().get("commit"),
                       "to": None, "error": str(exc)[:1000], "changes": []})
        _audit_after(db, request, "system.update_failed", str(exc)[:120])
        raise ApiError(409, "update_failed", str(exc)[:1000]) from exc
    system.record({"status": "updated", "how": "console", "by": who, "from": out["from"], "to": out["to"],
                   "changes": out["applied"], "steps": out["steps"]})
    _audit_after(db, request, "system.updated", f"{out['from']} -> {out['to']}")
    system.restart_soon()  # whatever became of the log line: the new code is in place
    return {**out, "restarting": True}


@router.get("/changelog")
def change_log():
    """Every version this server has run, newest first."""
    from .. import system
    return {"current": system.version(), "entries": system.changelog()}
