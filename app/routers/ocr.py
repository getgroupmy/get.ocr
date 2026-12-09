"""The client API: read a file now (/v1/ocr) or queue it (/v1/jobs)."""
from __future__ import annotations
from typing import Optional

import base64
import json
import re
import binascii
import secrets
import time

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError, PendingRollbackError
from sqlalchemy.exc import TimeoutError as SATimeoutError
from sqlalchemy.orm import Session

from .. import authenticity, copies, extract, hints, service, storage
from ..auth import require_client
from ..config import get_settings
from ..db import ApiClient, AuthenticityCheck, Correction, DocumentRecord, Job, get_db
from ..errors import ApiError, RequestTooLarge

router = APIRouter(prefix="/v1", tags=["ocr"])

_HINT = {
    "document_type": {"type": "string", "enum": list(hints.TYPES),
                      "description": "A hint, not `type`: what you already know the document to be, as one of the "
                                     "eKYC server's ids. It asks for no fields and changes nothing in the shape of "
                                     "the answer. A plain reading uses it to save work (see POST /v1/ocr). A value "
                                     "not in the list is ignored, never refused"},
    "document_name": {"type": "string", "description": "A hint: the same as people say it (\"Driving licence\"). "
                                                        "Accepted and not used"},
    "side": {"type": "string", "enum": list(hints.SIDES),
             "description": "A hint: which side of the document the picture shows. Accepted and not used yet: "
                            "both sides of a card are read the same way. Any other value is ignored"},
}
_MODEL = {"type": "string", "enum": ["auto", "never"], "default": "auto",
          "description": "'never': the language model is not asked in this call. A form (MyKad, a licence, a road tax "
                         "disc ...) is still read by position (read_by \"labels\"); a document only the model could read "
                         "is refused by /v1/extract with 422 needs_model, and by /v1/analyse with extract.status "
                         "\"failed\", error \"needs_model\". Not with engine=glm or vision"}
_FILE_BODY = {
    "requestBody": {"required": True, "content": {
        "multipart/form-data": {"schema": {"type": "object", "required": ["file"], "properties": {
            "file": {"type": "string", "format": "binary", "description": "Image (JPEG, PNG, WEBP, TIFF, BMP, GIF) or PDF"},
            "pages": {"type": "string", "description": "PDF pages to read, e.g. 1-3,7. Default: all"},
            "detail": {"type": "string", "enum": ["lines", "text"], "default": "lines",
                       "description": "'lines' adds every line with its position and confidence"},
            "pdf_password": {"type": "string",
                             "description": "The password of a protected PDF. Used once to open it and kept nowhere"},
            "force_ocr": {"type": "boolean", "default": False,
                          "description": "Read PDF pages as pictures even when they carry a text layer"},
            "type": {"type": "string", "enum": list(extract.TYPES),
                     "description": "/v1/extract: what the document is (default auto). "
                                    "/v1/jobs: send it to get fields instead of plain text"},
            "fields": {"type": "string",
                       "description": "With type=custom: the values to find. Names separated by commas, or JSON "
                                      '{"name": "string|number|date"} or {"name": {"type": ..., "description": ...}}'},
            "engine": {"type": "string", "enum": ["standard", "detect", "jawi", "arabic", "tamil", "thai", "glm", "vision"], "default": "standard",
                       "description": "'jawi' reads the lines in Jawi (Malay in Arabic script) with a model made "
                                      "for it and marks them \"script\": \"jawi\"; the other lines are read as usual. "
                                      "'detect' finds out by itself which of these scripts a page is in. 'arabic', 'tamil' and 'thai' do the same for those scripts (the model is fetched on first use). "
                                      "'glm' and 'vision' read each page with a vision model (handwriting, hard photos): "
                                      "slower, whole-page text, no line positions"},
            "task": {"type": "string", "enum": ["text", "table", "formula", "seal", "chart"], "default": "text",
                     "description": "With engine=glm or vision: what to ask the vision model for. "
                                    "'seal' (the words of a stamp) and 'chart' (a chart as a table) are engine=vision only"},
            "marks": {"type": "boolean", "default": False,
                      "description": "Experimental: also report tick boxes (with the text beside each and whether "
                                     "it is ticked) and patches of stamp ink on every page"},
            "split": {"type": "boolean", "default": False,
                      "description": "Extraction only: the file holds several documents scanned together; "
                                     "answer with one entry per document under 'documents'"},
            "codes": {"type": "boolean", "default": False,
                      "description": "Also read QR codes and barcodes on every page (extraction always looks for them)"},
            "include_text": {"type": "boolean", "default": False,
                             "description": "Extraction only: also return the full text that was read"},
            "model": _MODEL,
            "external_ref": {"type": "string",
                             "description": "Your own id for this document (at most 200 characters). It is kept with "
                                            "a job, and with the line every reading leaves in the record of "
                                            "documents read (GET /v1/documents)"},
            **_HINT,
        }}},
        "application/json": {"schema": {"type": "object", "required": ["file"], "properties": {
            "file": {"type": "string", "description": "The file, base64 encoded"},
            "pages": {"type": "string"}, "detail": {"type": "string", "enum": ["lines", "text"]},
            "force_ocr": {"type": "boolean"}, "type": {"type": "string"}, "include_text": {"type": "boolean"},
            "external_ref": {"type": "string"}, "model": _MODEL,
            **_HINT,
        }}},
    }},
}


def _truthy(v) -> bool:  # noqa: ANN001
    return v is True or str(v).strip().lower() in ("1", "true", "yes", "on")


# the options read as text. A JSON body may send one as a number; a list, an object or true is refused, where a
# hint (document_type, side) or a field this service does not know is passed over whatever it holds
_TEXT = ("pages", "detail", "engine", "task", "type", "model")
# the other options that take one value (a switch, or your own id): a list or an object in its place is refused,
# not turned into text and kept, or read as false
_ONE = ("external_ref", "pdf_password", "force_ocr", "include_text", "codes", "split", "marks")
# the options that name several things, which a form may send as the same field more than once
_LISTS = ("expect", "want")
_NAMES_TEXT = 2000  # characters in one value of such an option: far more than every kind's name together
_NAMES = 200        # names in one such option, before any is looked up


async def read_fields(request: Request, not_here=(), unlock: bool = True,  # noqa: ANN001
                      at_least_mb: int = 0) -> tuple[bytes, dict]:
    """(the uploaded file ready to be read, every other option as it was sent), from a multipart form
    or a JSON body with the file in base64. An option that is read as text may be a number in JSON,
    and is then the text it would be in a form; a list, an object or true in its place is refused.
    A protected PDF is opened here with its password, so neither the file as it was sent nor the
    password is among the options or goes any further. An option named in `not_here` is not
    checked for one value here: the call refuses it itself, with what to send instead. `unlock` False:
    the file is taken exactly as sent, and a pdf_password is refused. `at_least_mb`: the call takes
    files at least this large, whatever the service's own limit."""
    limit = max(get_settings().max_upload_bytes, at_least_mb * 1024 * 1024)
    too_large = ApiError(413, "too_large", f"the file is larger than {limit // (1024 * 1024)} MB")
    ctype = request.headers.get("content-type", "").lower()
    is_json = ctype.startswith("application/json")
    declared = request.headers.get("content-length", "")
    allowed = limit * 4 // 3 + 65536 if is_json else limit + 65536  # base64 is a third larger
    if declared.isdigit() and int(declared) > allowed:
        raise too_large
    fields: dict = {}
    if is_json:
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > allowed:
                raise too_large
        try:
            fields = json.loads(bytes(raw))
            data = base64.b64decode(fields["file"], validate=True)
            fields = dict(fields.items())
        except (ValueError, KeyError, TypeError, AttributeError, binascii.Error, RecursionError) as exc:
            # not JSON, not an object, no file in it, or lists nested deeper than anything this call takes
            raise ApiError(422, "bad_request", 'send JSON like {"file": "<base64>"}') from exc
        del raw
        for name in _TEXT:
            value = fields.get(name)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                fields[name] = repr(value)
            elif value is not None and not isinstance(value, str):
                raise ApiError(422, "bad_request", f"'{name}' takes text or a number")
        for name in _ONE:
            if name in not_here:
                continue
            if isinstance(fields.get(name), (list, dict)):
                raise ApiError(422, "bad_request", f"'{name}' takes one value, not a list or an object")
    elif ctype.startswith("multipart/form-data"):
        try:
            form = await request.form(max_files=1, max_fields=20)
        except RequestTooLarge:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ApiError(422, "bad_request", "the form could not be read: send one file, in a field named 'file', "
                                               "and at most 20 other fields") from exc
        try:
            upload = form.get("file")
            if upload is None or isinstance(upload, str):
                raise ApiError(422, "bad_request", "send the document in a form field named 'file'")
            data = await upload.read(limit + 1)
            for name in form.keys():
                texts = [value for value in form.getlist(name) if isinstance(value, str)]
                if texts:  # a field sent more than once: every value of an option that names several, else the last
                    fields[name] = texts if name in _LISTS and len(texts) > 1 else texts[-1]
        finally:
            await form.close()  # the upload's own copy of the file is let go of here, not when the request ends
    else:
        raise ApiError(415, "bad_request", "send multipart/form-data with a 'file' field, or JSON with base64 'file'")
    fields.pop("file", None)
    password = fields.pop("pdf_password", None)
    if len(data) > limit:
        raise too_large
    if not data:
        raise ApiError(422, "bad_request", "the file is empty")
    if password and not unlock:
        raise ApiError(422, "bad_request", "this call takes the file exactly as it was uploaded: leave pdf_password out")
    if password:  # used here once to open the file; it is not kept with the job or written anywhere
        from ..documents import unlock
        data = await run_in_threadpool(unlock, data, str(password)[:200])
    return data, fields


def _ref(fields: dict) -> Optional[str]:
    ref = fields.get("external_ref")
    return str(ref)[:200] if ref else None


async def read_input(request: Request, model_option: bool = True) -> tuple[bytes, dict, Optional[str]]:
    """The uploaded file, the reading options and external_ref, from a
    multipart form or a JSON body with the file in base64. `model_option` False: the form's `model`
    is no option of the reading (the console's Try it names an installed model with it)."""
    data, fields = await read_fields(request)
    options = service.clean_options(fields.get("pages"), fields.get("detail"), _truthy(fields.get("force_ocr", False)),
                                    fields.get("type"), _truthy(fields.get("include_text", False)),
                                    fields.get("fields"), _truthy(fields.get("codes", False)),
                                    _truthy(fields.get("split", False)), fields.get("engine"), fields.get("task"),
                                    _truthy(fields.get("marks", False)),
                                    fields.get("model") if model_option else None)
    hint = hints.clean(fields.get("document_type"), fields.get("document_name"), fields.get("side"))
    if hint:  # what the sender knows the document to be: never refused, used where it saves work
        options["hint"] = hint
    return data, options, _ref(fields)


def _several(fields: dict, name: str) -> tuple:
    """(the names an option that takes several was sent with, whether it was sent at all). They may
    come as one text with commas between them, as a JSON list, or as the same form field sent more
    than once. What is sent is bounded before any name is looked up."""
    sent = fields.get(name)
    bad = ApiError(422, "bad_" + name, f"{name} takes names separated by commas, or a JSON list of names")
    if sent is None:  # a form without the field, a JSON body without the key or with null
        return [], False
    values: list = []
    for one in sent if isinstance(sent, list) else [sent]:
        if not isinstance(one, str) or len(one) > _NAMES_TEXT:
            raise bad
        if one.lstrip().startswith("["):  # a JSON list sent in a form field
            try:
                one = json.loads(one)
            except (ValueError, RecursionError) as exc:
                raise bad from exc
            if not isinstance(one, list) or not all(isinstance(v, str) for v in one):
                raise bad
        values += one if isinstance(one, list) else one.split(",")
        if len(values) > _NAMES:
            raise bad
    return [v.strip().lower() for v in values if v.strip()], True


@router.post("/ocr", openapi_extra=_FILE_BODY, summary="Read a file now")
async def ocr_now(request: Request, client: ApiClient = Depends(require_client), db: Session = Depends(get_db)):
    """Reads an image or a short PDF and answers with the text. The text is not stored. One line goes
    into the record of documents read (GET /v1/documents): the time, the number of pages, the kind of
    document it was found to be and your `external_ref` if you sent one. A copy of the file is kept
    encrypted on this server for the owner to look at in the console, 7 days at most
    (`OCR_AUDIT_COPY_DAYS`), then destroyed; it goes at once with its line (DELETE /v1/documents/{id}).

    **A hint of what the document is.** `document_type`, `document_name` and `side` say what you already
    know the document to be (the eKYC server sends them with every picture). They are optional, are not
    the `type` option and ask for no fields: the answer is the same plain reading, with `text` as always.
    A value this service does not know is ignored, never refused.

    What a hint changes: with `document_type` one of `national_id`, `driving_licence`,
    `residence_permit`, `refugee_card` or `foreign_worker_card`, a picture longer than 1280 dots is
    read as a card. A card holds a few lines of large print, and finding where the lines stand is most
    of the work of a reading, so they are looked for on a copy of the picture 1280 dots long; each line
    is then read from the picture as it was sent. That takes about half the time (measured: 2.1 times
    as fast on a card filling a 2000-dot photo, on four CPU cores) and such a page says `"read_as": "card"`. Where the first
    look shows small print or next to nothing (a page of text sent as a card, a card far from the
    camera), the picture is read whole as without a hint, which then costs that first look more.

    What it does not change: every other `document_type` (a passport, a visa, a road tax disc and the
    paper documents) is read exactly as without a hint, since small print needs the whole picture.
    `side` and `document_name` are not used. The answer's own `document_type` is still worked out from
    what was read, never taken from the hint (that takes about 2 ms, so there is nothing to save).
    A PDF's stored text, the script readers (`engine=jawi` ...) and the vision readers take no hint,
    and neither does field extraction (`type`, /v1/extract), whose readers go by where each line stands."""
    data, options, ref = await read_input(request)
    options["extract"] = None  # plain reading here; fields come from /v1/extract
    return await _now(db, client, data, options, "sync", ref)


async def _now(db: Session, client: ApiClient, data: bytes, options: dict, kind: str, ref: Optional[str] = None) -> dict:
    began = time.monotonic()
    try:
        result = await run_in_threadpool(service.run, data, options, get_settings().sync_max_pages)
    except ApiError as exc:
        if kind == "extract":
            service.note_slow_failure("/v1/extract", exc, options.get("extract") or "auto", time.monotonic() - began)
        _keep(db, lambda: service.record_usage(db, client.id, kind, False, 0, len(data), 0))
        raise
    if kind == "extract":
        service.note_if_slow("/v1/extract", result, options.get("extract") or "auto")

    def bookkeeping() -> None:
        service.record_usage(db, client.id, kind, True, len(result["pages"]), len(data), result["duration_ms"])
        # what kind it was, never its content; the file itself is kept encrypted for the owner, 7 days at most
        service.record_document(db, client.id, "sync", result, external_ref=ref, data=data)
        service.apply_corrections(db, client.id, result)
        service.note_duplicates(db, client.id, data, result)
    _keep(db, bookkeeping, result)
    return result


def _keep(db: Session, write, result: Optional[dict] = None) -> None:  # noqa: ANN001
    """Write a call's usage line (and its record line, corrections and duplicates) and commit them
    before the answer leaves, so the line can be asked for at once. Never fails the call: the
    connection is taken again here, after the reading (auth.release gave it back), and a server too
    busy to give one in time, or any other failure, loses the lines and never the reading or its error.
    `result`: the answer, whose keys for remembered corrections and duplicates are then given as
    unknown (null, none corrected) rather than left out."""
    try:
        write()
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        busy = isinstance(exc, (SATimeoutError, OperationalError, PendingRollbackError))
        service.log.warning("the usage count and the record line of a call were not kept: %s", type(exc).__name__,
                            exc_info=not busy)  # a server too busy says so in a line; anything else, in full
        if result is not None:
            _unknown_memory(result)


def _unknown_memory(result: dict) -> None:
    """The keys the memory of corrections and duplicates gives, where it could not be asked."""
    duplicates = get_settings().duplicate_days > 0
    for doc in result.get("documents") or ([result] if "fields" in result else []):
        doc.setdefault("corrected_from_memory", {})
        if duplicates:
            doc.setdefault("duplicate", {"same_document_first_seen": None})
    if duplicates:
        result.setdefault("duplicate_file_first_seen", None)


@router.post("/searchable", openapi_extra=_FILE_BODY, summary="Turn a scan into a searchable PDF")
async def searchable_pdf(request: Request, client: ApiClient = Depends(require_client), db: Session = Depends(get_db)):
    """Answers with a PDF of the same pages with the text that was read laid invisibly over each line,
    so it can be searched and copied. A PDF that already carries text is returned unchanged. Latin
    script only. Nothing is stored."""
    from .. import searchable
    data, options, _ = await read_input(request)
    try:
        pdf, pages = await run_in_threadpool(searchable.build, data, options.get("pages"), get_settings().sync_max_pages,
                                          options.get("engine") if options.get("engine") in ("detect", "jawi", "arabic", "tamil", "thai") else None)
    except ApiError:
        _keep(db, lambda: service.record_usage(db, client.id, "sync", False, 0, len(data), 0))
        raise
    _keep(db, lambda: service.record_usage(db, client.id, "sync", True, pages, len(data), 0))
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": 'attachment; filename="searchable.pdf"'})


@router.get("/types", summary="The kinds of document /v1/extract understands")
def types(client: ApiClient = Depends(require_client)):
    """Each kind with its fields, the name of its list of lines, its checks, and the versions or
    layouts of it that an answer tells apart as `document_layout` (`layouts`: empty for most kinds)."""
    return {"types": extract.catalogue()}


@router.post("/corrections", status_code=201, summary="Report a value that was read wrongly")
async def add_correction(request: Request, client: ApiClient = Depends(require_client), db: Session = Depends(get_db)):
    """`{"document_type": "invoice", "field": "supplier_name", "original": "ACME SUPPLlES", "corrected":
    "ACME SUPPLIES"}`. From then on, the same misreading of that text field in that kind of document is
    replaced for this client, and the answer says so under `corrected_from_memory`. Text fields only."""
    try:
        body = await request.json()
        kind, field = str(body["document_type"])[:40], str(body["field"])[:60]
        original, corrected = str(body["original"])[:500], str(body["corrected"])[:500]
    except (ValueError, KeyError, TypeError) as exc:
        raise ApiError(422, "bad_request", "send document_type, field, original and corrected") from exc
    if not original.strip() or not corrected.strip() or original == corrected:
        raise ApiError(422, "bad_request", "original and corrected must be two different pieces of text")
    row = Correction(client_id=client.id, match=service.correction_key(kind, field, original),
                     detail={"document_type": kind, "field": field, "original": original, "corrected": corrected})
    db.add(row)
    db.flush()
    return {"id": row.id, **row.detail}


@router.get("/corrections", summary="The corrections this client has reported")
def list_corrections(client: ApiClient = Depends(require_client), db: Session = Depends(get_db)):
    rows = db.scalars(select(Correction).where(Correction.client_id == client.id).order_by(Correction.at.desc()).limit(500))
    return {"corrections": [{"id": r.id, "at": r.at.isoformat() + "Z", **r.detail} for r in rows]}


@router.delete("/corrections/{correction_id}", status_code=204, summary="Forget a correction")
def delete_correction(correction_id: int, client: ApiClient = Depends(require_client), db: Session = Depends(get_db)):
    row = db.get(Correction, correction_id)
    if row is None or row.client_id != client.id:
        raise ApiError(404, "not_found", "correction not found")
    db.delete(row)
    return Response(status_code=204)


@router.post("/match", summary="Compare extracted documents with each other")
async def match_documents(request: Request, client: ApiClient = Depends(require_client)):
    """Send the `fields` you got from /v1/extract. `{"compare": {"a": fields, "b": fields}}` sets an
    invoice against its purchase or delivery order, line by line. `{"reconcile": {"statement": fields,
    "documents": [{"ref": "your id", "fields": fields}], "days": 7}}` finds the statement line that
    pays each document. Nothing is read or stored; no model is used."""
    from .. import match
    try:
        body = await request.json()
        if "compare" in body:
            return match.compare(body["compare"]["a"], body["compare"]["b"])
        if "reconcile" in body:
            r = body["reconcile"]
            return match.reconcile(r["statement"], list(r["documents"]), int(r.get("days", 7)))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ApiError(422, "bad_request", "send {\"compare\": {\"a\": …, \"b\": …}} or "
                                           "{\"reconcile\": {\"statement\": …, \"documents\": […]}}") from exc
    raise ApiError(422, "bad_request", "send 'compare' or 'reconcile'")


@router.post("/extract", openapi_extra=_FILE_BODY, summary="Read a file and extract its fields")
async def extract_now(request: Request, client: ApiClient = Depends(require_client), db: Session = Depends(get_db)):
    """Reads an invoice, receipt, bank statement or order list and answers with
    its fields, its lines, and checks on them. The text is turned into fields by
    a language model running on this server; nothing is sent elsewhere, and the text and the
    fields are not stored. One line per document goes into the record of documents read
    (GET /v1/documents): its kind, its pages and your `external_ref` if you sent one. A copy of the
    file is kept encrypted for the owner, 7 days at most (`OCR_AUDIT_COPY_DAYS`), then destroyed."""
    data, options, ref = await read_input(request)
    options["extract"] = options["extract"] or "auto"
    result = await _now(db, client, data, options, "extract", ref)
    accept = request.headers.get("accept", "").lower()
    if "text/csv" in accept:
        layout = re.search(r"profile=\"?([a-z0-9-]+)", accept)
        text = bank_csv(result, layout.group(1)) if layout else rows_csv(result)
        return Response(text, media_type="text/csv; charset=utf-8")
    return result


_KINDS = [t for t in extract.TYPES if t not in extract.WAYS_OF_READING]
_EXPECT = {"type": "array", "items": {"type": "string", "enum": _KINDS},
           "description": "The kinds of document this file should be, as GET /v1/types lists them (at most "
                          f"{extract.MAX_EXPECTED}). Send the field once for each kind, or once with commas between them "
                          "(`driving_licence,vocational_licence`), or a JSON list. Left out: nothing is expected, and "
                          "`matches_expected` is null"}
_WANT = {"type": "array", "items": {"type": "string", "enum": list(service.WANTS)},
         "description": "What to answer with: `identify` (always given), `read` (the text, as POST /v1/ocr gives "
                        "it), `extract` (the fields). Sent as `expect` is. Left out: `identify,extract`"}
_SHARED = ("file", "pages", "detail", "pdf_password", "force_ocr", "engine", "marks", "codes", "external_ref", "model")
_ANALYSE_BODY = {
    "requestBody": {"required": True, "content": {
        "multipart/form-data": {"schema": {"type": "object", "required": ["file"], "properties": {
            **{k: v for k, v in _FILE_BODY["requestBody"]["content"]["multipart/form-data"]["schema"]["properties"].items()
               if k in _SHARED}, "expect": _EXPECT, "want": _WANT}}},
        "application/json": {"schema": {"type": "object", "required": ["file"], "properties": {
            "file": {"type": "string", "description": "The file, base64 encoded"}, "expect": _EXPECT, "want": _WANT,
            "pages": {"type": "string"}, "detail": {"type": "string", "enum": ["lines", "text"]},
            "force_ocr": {"type": "boolean"}, "codes": {"type": "boolean"}, "external_ref": {"type": "string"},
            "model": _MODEL}}},
    }},
}
# options of the other calls that this one does not take, each with what to send or call instead
_NOT_HERE = {
    "type": "this call takes 'expect', the kinds the document should be; to read a paper as one kind whatever it "
            "is, use POST /v1/extract",
    "document_type": "this call takes 'expect', with the kinds as GET /v1/types lists them",
    "fields": "your own list of fields is read by POST /v1/extract with type=custom",
    "split": "a file of several documents is read by POST /v1/extract with split=true",
    "include_text": "the text is asked for with want=read",
}


@router.post("/analyze", include_in_schema=False)  # the same call, spelt the other way
@router.post("/analyse", openapi_extra=_ANALYSE_BODY, summary="Say what a document is, whether it is the one expected, and read it")
async def analyse_now(request: Request, client: ApiClient = Depends(require_client), db: Session = Depends(get_db)):
    """One reading of a file answers three questions: what the document is, whether it is what you
    asked your user for, and what it says. Nothing of what is read is stored: one line goes in the
    record of documents read (its kind as found, its pages, your `external_ref`), and a copy of the
    file is kept encrypted for the owner, 7 days at most (`OCR_AUDIT_COPY_DAYS`), then destroyed.

    **`identify`** is always in the answer, and is worked out from the pages alone before any field is
    read: the same whatever else you ask for, with the model running or not.
    `type` and `label` name the document (null: no name), `layout` and `layout_label` its version where
    the page shows one, and `named_by` says how the name is known, strongest first: `form` (the page is
    that form by the kind's own test: its heading standing as a heading over what the form prints),
    `heading` (the title the page carries as a title), `words` (no page says what it is in a title: the
    text uses that kind's words, or the page is known by what it prints, such as its own number;
    nothing else was checked). `page` is the page that named it. Without a name, `reason` is `no_text`
    (nothing could be read: ask for a better picture) or `not_recognised`. `also` lists what else the
    first three pages are, for a file that holds more than one paper.

    **`expect`** says which kinds the document should be. `matches_expected` is then `true` (it is one
    of them: the first of the first three pages that says so names the document, so the paper may come
    behind a cover page), `false` (its first page says, by its form or its heading, that it is another
    paper, and that leaves none of the expected kinds open: `type` names which), or `null` (it does not
    say what it is, or what it says does not settle it; without `expect`, always). A name by `words`
    can show that a document is what you expect and is never taken as proof that it is not, and words
    never name a kind that is found by its form. What a reader can make of a page it is told to read
    is no evidence either way: a kind whose `identified_by` in GET /v1/types is empty can never be
    confirmed.

    **`extract`** (asked for with `want`, and by default) is always an object. `status` is `done`
    (`read_as`, `read_by`, `fields`, `checks`, `checks_passed`, `evidence`, `sources` and the rest, as
    POST /v1/extract gives them), `skipped`, or `failed` (`error`, `message`, and `retryable`: whether
    the same request may work later). The fields are not read from a document that says it is another
    kind than expected (`skipped`, reason `not_expected`). With nothing expected the file is read as
    POST /v1/extract reads one with type=auto; with one kind expected, as that kind; with several, as
    the one it was found to be, else the only one whose reader can read it, else the one whose words it
    uses most, else it is `skipped` with reason `cannot_tell_which` (the choice never hangs on the order
    the kinds were sent in). A document whose `matches_expected` is `null` is thus
    read on your word: `read_as` says as what, and only `identify` says what it is. A part that cannot
    be had (no text, the model not running or too slow) never fails the call: the answer is in within
    about 80 seconds, with `identify` whole and the part marked `failed`.

    **`read`** (with `want=read`) holds `text` and `pages` as POST /v1/ocr gives them.

    A file longer than this server reads at once is read on its first pages (`pages_read` of
    `page_count`); send `pages` to choose others. `codes` lists the QR codes and barcodes found."""
    data, fields = await read_fields(request, not_here=_NOT_HERE)
    for name, instead in _NOT_HERE.items():
        if fields.get(name) not in (None, "", False):
            raise ApiError(422, "bad_request", f"'{name}' is not an option of this call: {instead}")
    expected = extract.clean_expect(_several(fields, "expect")[0])
    want = service.clean_want(*_several(fields, "want"))
    options = service.clean_options(fields.get("pages"), fields.get("detail"), _truthy(fields.get("force_ocr", False)),
                                    codes=_truthy(fields.get("codes", False)), reader=fields.get("engine"),
                                    task=fields.get("task"), find_marks=_truthy(fields.get("marks", False)),
                                    model=fields.get("model"))
    if options["task"] != "text":
        raise ApiError(422, "bad_task", "this call reads a document's text: leave 'task' out")
    ref = _ref(fields)
    asked = {"want": want, "expect": expected, "answer_by": time.monotonic() + get_settings().analyse_seconds}
    usage = "extract" if "extract" in want else "sync"
    began = time.monotonic()
    try:
        result = await run_in_threadpool(service.analyse, data, options, asked, get_settings().sync_max_pages)
    except ApiError as exc:
        service.note_slow_failure("/v1/analyse", exc, expected or "auto", time.monotonic() - began)
        _keep(db, lambda: service.record_usage(db, client.id, usage, False, 0, len(data), 0))
        raise
    service.note_if_slow("/v1/analyse", result, expected or "auto")
    part = result.get("extract") or {}
    failed = part.get("status") == "failed"  # the fields were asked for and could not be had: counted as a failure,
    read = {"document_type": part["read_as"], "fields": part["fields"]} if part.get("status") == "done" else {}

    def bookkeeping() -> None:
        service.record_usage(db, client.id, usage, not failed, result["pages_read"], len(data), result["duration_ms"])  # work and all
        # the record takes what the document was found to be: never what the caller expected or what it was read as
        service.record_document(db, client.id, "sync", {"identified_type": result["identify"]["type"], "pages": result["pages"]},
                                external_ref=ref, data=data)
        service.apply_corrections(db, client.id, read)
        # a file whose fields could not be had is sent again: that sending is then no duplicate of this one
        service.note_duplicates(db, client.id, data, read, remember=not failed)
    _keep(db, bookkeeping, read)
    part.update({k: read[k] for k in ("corrected_from_memory", "duplicate") if k in read})
    result["duplicate_file_first_seen"] = read.get("duplicate_file_first_seen")
    return result


def bank_csv(result: dict, layout: str) -> str:
    """A statement's transactions in a layout an accounting system imports.
    quickbooks-3: Date, Description, Amount (money out negative). quickbooks-4: Date, Description,
    Credit, Debit. Both as QuickBooks Online documents them: dates dd/mm/yyyy, no zeros, no thousands
    separators. generic: Date, Description, Reference, Money out, Money in, Balance, for systems whose
    import lets you map the columns (SQL Account, AutoCount, Bukku). xero: the columns of Xero's
    bank statement template (*Date, *Amount, Payee, Description, Reference, Check Number), money
    out negative; Payee is left empty, since a statement does not say who it is apart from the description."""
    import csv
    import io
    if layout not in ("quickbooks-3", "quickbooks-4", "xero", "generic"):
        raise ApiError(422, "bad_profile", "profile must be quickbooks-3, quickbooks-4, xero or generic")
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    head = {"quickbooks-3": ["Date", "Description", "Amount"], "quickbooks-4": ["Date", "Description", "Credit", "Debit"],
            "xero": ["*Date", "*Amount", "Payee", "Description", "Reference", "Check Number"],
            "generic": ["Date", "Description", "Reference", "Money out", "Money in", "Balance"]}[layout]
    writer.writerow(head)

    def money(v) -> str:  # noqa: ANN001
        return "" if v in (None, 0) else f"{v:.2f}"

    for doc in result.get("documents") or [result]:
        for t in (doc.get("fields") or {}).get("transactions") or []:
            day = t.get("date") or ""
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                day = f"{day[8:]}/{day[5:7]}/{day[:4]}"
            text = " ".join(str(t.get("description") or "").split())
            if layout == "quickbooks-3":
                amount = (t.get("credit") or 0) - (t.get("debit") or 0)
                writer.writerow([day, text, money(amount)])
            elif layout == "quickbooks-4":
                writer.writerow([day, text, money(t.get("credit")), money(t.get("debit"))])
            elif layout == "xero":
                amount = (t.get("credit") or 0) - (t.get("debit") or 0)
                writer.writerow([day, f"{amount:.2f}", "", text, t.get("reference") or "", ""])
            else:
                writer.writerow([day, text, t.get("reference") or "", money(t.get("debit")), money(t.get("credit")),
                                 money(t.get("balance"))])
    return out.getvalue()


def rows_csv(result: dict) -> str:
    """The list of lines of an extraction (transactions, line items, rows) as CSV, for a spreadsheet.
    With several documents in the file, a first column says which one each row is from."""
    import csv
    import io
    documents = result.get("documents") or [result]
    out = io.StringIO()
    writer, header = csv.writer(out), None
    for n, doc in enumerate(documents, 1):
        rows = next((v for v in (doc.get("fields") or {}).values() if isinstance(v, list) and v
                     and isinstance(v[0], dict)), [])
        for row in rows:
            if header is None:
                header = list(row)
                writer.writerow((["document"] if len(documents) > 1 else []) + header)
            writer.writerow(([n] if len(documents) > 1 else []) + [row.get(k, "") if row.get(k) is not None else ""
                                                                 for k in header])
    return out.getvalue()


def job_out(job: Job, with_result: bool = True) -> dict:
    out = {
        "id": job.id,
        "status": job.status,
        "external_ref": job.external_ref,
        "pages": job.pages,
        "error": job.error,
        "error_message": job.error_message,
        "created_at": job.created_at.isoformat() + "Z",
        "completed_at": job.completed_at.isoformat() + "Z" if job.completed_at else None,
        "result_available": job.status == "completed" and not job.result_purged,
    }
    if job.status == "completed" and not job.result_purged and isinstance(job.result, dict) and "documents" not in job.result:
        # what the document was found to be, as its result says it (a file that held several names each one there)
        out.update({k: job.result.get(k) for k in ("document_type", "identified_type", "document_label") if k in job.result})
        # a result kept from before this key existed has none: it is then not known
        out.update({k: job.result.get(k) for k in ("document_layout", "document_layout_label")})
    if with_result:
        out["result"] = job.result if job.status == "completed" else None
    return out


def _get(db: Session, client: ApiClient, job_id: str) -> Job:
    job = db.get(Job, job_id)
    if job is None or job.client_id != client.id:
        raise ApiError(404, "not_found", "job not found")
    return job


@router.post("/jobs", status_code=202, openapi_extra=_FILE_BODY, summary="Queue a file")
async def create_job(request: Request, client: ApiClient = Depends(require_client), db: Session = Depends(get_db)):
    """For long PDFs. Answers at once with a job id; the result comes by signed
    webhook, or poll GET /v1/jobs/{id}. The file is kept encrypted until it has
    been read, then deleted."""
    data, options, ref = await read_input(request)
    waiting = db.scalar(select(func.count()).select_from(Job).where(Job.status.in_(("queued", "processing"))))
    if waiting >= get_settings().max_queue:
        raise ApiError(429, "queue_full", "too many documents are waiting; try again shortly")
    job = Job(id="job_" + secrets.token_hex(12), client_id=client.id, external_ref=ref, options=options,
              size_bytes=len(data))
    storage.save(job.id, data)
    db.add(job)
    db.commit()
    service.enqueue(job.id)
    return job_out(job, with_result=False)


@router.get("/documents", summary="The documents you had read, each named by its kind")
def list_documents(document_type: Optional[str] = None, external_ref: Optional[str] = None, limit: int = 50,
                   client: ApiClient = Depends(require_client), db: Session = Depends(get_db)):
    """One line for every document this client had read, newest first: when, how, how many pages
    and what kind of document it was found to be. `document_type=none` lists the ones that were
    not recognised. Nothing of a document's content is kept in this record."""
    q = select(DocumentRecord).where(DocumentRecord.client_id == client.id).order_by(DocumentRecord.id.desc())
    if document_type:
        q = q.where(DocumentRecord.document_type.is_(None) if document_type == "none"
                    else DocumentRecord.document_type == document_type)
    if external_ref:
        q = q.where(DocumentRecord.external_ref == external_ref)
    return {"documents": [service.document_out(r) for r in db.scalars(q.limit(max(1, min(limit, 200))))]}


@router.delete("/documents/{record_id}", status_code=204, summary="Remove a line from the record of documents read")
def delete_document(record_id: str, client: ApiClient = Depends(require_client), db: Session = Depends(get_db)):
    """Removes one line of this client's own record. The line of a job also goes when the job is deleted."""
    row = db.scalar(select(DocumentRecord).where(DocumentRecord.public_id == record_id,
                                                 DocumentRecord.client_id == client.id))
    if row is None:
        raise ApiError(404, "not_found", "document record not found")
    copies.forget(db, "document", [row.public_id])  # the copy of its file goes with it
    db.delete(row)
    return Response(status_code=204)


@router.get("/jobs", summary="List your jobs")
def list_jobs(status: Optional[str] = None, external_ref: Optional[str] = None, limit: int = 50,
              client: ApiClient = Depends(require_client), db: Session = Depends(get_db)):
    q = select(Job).where(Job.client_id == client.id).order_by(Job.created_at.desc()).limit(max(1, min(limit, 200)))
    if status:
        q = q.where(Job.status == status)
    if external_ref:
        q = q.where(Job.external_ref == external_ref)
    return {"jobs": [job_out(j, with_result=False) for j in db.scalars(q)]}


@router.get("/jobs/{job_id}", summary="A job and, once completed, its result")
def get_job(job_id: str, client: ApiClient = Depends(require_client), db: Session = Depends(get_db)):
    return job_out(_get(db, client, job_id))


@router.delete("/jobs/{job_id}", status_code=204, summary="Delete a job, its file and its result")
def delete_job(job_id: str, client: ApiClient = Depends(require_client), db: Session = Depends(get_db)):
    job = _get(db, client, job_id)
    storage.delete(job.id)
    rows = db.scalars(select(DocumentRecord).where(DocumentRecord.job_id == job.id)).all()
    copies.forget(db, "document", [r.public_id for r in rows])  # and the copies of the file kept for the owner
    for row in rows:
        db.delete(row)  # the lines the job left in the record of documents read go with it
    db.delete(job)
    return Response(status_code=204)


_AUTH_BODY = {
    "requestBody": {"required": True, "content": {
        "multipart/form-data": {"schema": {"type": "object", "required": ["file"], "properties": {
            "file": {"type": "string", "format": "binary",
                     "description": "The file as the driver uploaded it (JPEG, PNG, HEIC, WebP or PDF), at least up to "
                                    "15 MB. input_sha256 in the answer is the hash of exactly these bytes"},
            "document_type": {"type": "string", "enum": list(authenticity.DOCUMENT_TYPES),
                              "description": "What the picture should be. Any other value is refused (422)"},
            "side": {"type": "string", "description": "front, back, page-N, photo-front, photo-back, photo-left or "
                                                      "photo-right. Any other value is refused (422)"},
        }}},
    }},
}


@router.post("/authenticity/check", openapi_extra=_AUTH_BODY, summary="Look for signs that a document picture was altered")
async def authenticity_check(request: Request, client: ApiClient = Depends(require_client),
                             db: Session = Depends(get_db)):
    """Classical image forensics on a driver's document picture, vehicle photo or PDF, all of it on this
    server: a region copied within the picture (`copy_move`), a patch carrying another JPEG compression
    (`recompressed_regions`), a region whose noise differs sharply where one of those is found (`splice`),
    a photo of a screen or a screenshot that is not the MyJPJ app's (`screen_capture`), an editor's name
    or impossible dates in the file's metadata (`metadata_inconsistent`), a picture too small or too
    blurred to judge (`low_quality`), or a file that is not a picture or PDF (`unsupported_file`).
    `ai_generated`, `ai_edited` and `text_altered` are listed with result "skip": not judged yet.

    `status` is `suspicious` (action `resubmit`) on any high-severity reason, else `inconclusive`
    (`review`; `resubmit` for low_quality; `retry` for a temporary problem), else `clear` (`continue`).
    `screen_capture` (a screenshot or a photo of a screen) and `metadata_inconsistent` are informational
    (low) and never change the status on their own. An empty `document_type` or `side` is taken as not
    sent. `clear` says nothing was found, never that the document is genuine. Nothing read from the picture
    is stored: one line per call keeps the status, the reason codes and the file's hash, and a copy of the
    file is kept encrypted for the owner, 7 days at most (`OCR_AUDIT_COPY_DAYS`), then destroyed."""
    data, fields = await read_fields(request, unlock=False, at_least_mb=authenticity.MIN_UPLOAD_MB)
    document_type = authenticity.clean_document_type(fields.get("document_type"))
    side = authenticity.clean_side(fields.get("side"))
    result = await run_in_threadpool(authenticity.check, data, document_type, side, get_settings().sync_max_pages,
                                     authenticity.ocr_lines)
    ms = result.pop("_duration_ms", 0)
    pages = len({c["page"] for c in result["checks"]})
    codes = [r["code"] for r in result["reasons"]]
    failed = "unsupported_file" in codes or result["recommended_action"] == "retry"
    service.record_usage(db, client.id, "authcheck", not failed, 0 if failed else pages, len(data), ms)
    db.add(AuthenticityCheck(check_id=result["check_id"], client_id=client.id, input_sha256=result["input_sha256"],
                             document_type=document_type, side=side, status=result["status"],
                             reasons=",".join(sorted(set(codes)))[:300], policy_version=result["policy_version"],
                             duration_ms=ms))
    copies.keep(db, "authenticity", [result["check_id"]], client.id, data)  # for the owner, 7 days at most; never raises
    try:
        db.commit()  # before the answer leaves
    except Exception as exc:  # noqa: BLE001 - keeping the count and the line never fails a check
        db.rollback()
        service.log.warning("the usage count and the line of an authenticity check were not kept: %s", type(exc).__name__)
    return result
