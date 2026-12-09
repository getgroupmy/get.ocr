"""Reading a document, the job queue, and housekeeping."""
from __future__ import annotations
from typing import Optional

import contextlib
import logging
import queue
import re
import secrets
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import codes, copies, crypto, engine, extract, gaps, hints, jawi, lists, marks, orders, scripts, signatures, storage, vision, webhooks
from .config import get_settings
from .db import (ApiClient, AuthenticityCheck, Correction, DocumentRecord, Job, Route, Seen, Usage, session_scope,
                 utcnow)
from .documents import Document, parse_pages
from .errors import ApiError

log = logging.getLogger("ocr.service")
DETAILS = ("lines", "text")
READERS = ("standard", "detect", "jawi", "arabic", "tamil", "thai", "glm", "vision")
VISION = ("glm", "vision")
MODELS = ("auto", "never")  # model=never: the language model is not asked in this call


def clean_model(value) -> str:  # noqa: ANN001
    """The `model` option: "auto" (the model reads what no reader by position can) or "never"."""
    model = (value if isinstance(value, str) else "auto" if value is None else repr(value)).strip().lower() or "auto"
    if model not in MODELS:
        raise ApiError(422, "bad_request", "model must be 'auto' or 'never'")
    return model


def clean_options(pages: Optional[str], detail: Optional[str], force_ocr: bool, extract_type: Optional[str] = None,
                  include_text: bool = False, fields=None, codes: bool = False, split: bool = False,  # noqa: ANN001
                  reader: Optional[str] = None, task: Optional[str] = None, find_marks: bool = False,
                  model: Optional[str] = None) -> dict:
    reader = (reader or "standard").strip().lower()
    if reader not in READERS:
        raise ApiError(422, "bad_engine", "engine must be one of: " + ", ".join(READERS))
    model = clean_model(model)
    if model == "never" and reader in VISION:
        raise ApiError(422, "bad_request", f"engine={reader} reads the page with a vision model: leave model=never out")
    task = (task or "text").strip().lower()
    if task not in vision.TASKS:
        raise ApiError(422, "bad_task", "task must be one of: " + ", ".join(vision.TASKS))
    if task in vision.ONLY_SECOND and reader != "vision":
        raise ApiError(422, "bad_task", f"task={task} is read by engine=vision only")
    detail = (detail or "lines").lower()
    if detail not in DETAILS:
        raise ApiError(422, "bad_detail", "detail must be 'lines' or 'text'")
    extract_type = (extract_type or "").strip().lower() or None
    if extract_type and extract_type not in extract.TYPES:
        raise ApiError(422, "bad_type", "type must be one of: " + ", ".join(extract.TYPES))
    wanted = extract.clean_fields(fields) if extract_type == "custom" else None
    if extract_type == "custom" and not wanted:
        raise ApiError(422, "bad_fields", "type=custom needs 'fields': the values to find in the document")
    return {"pages": (pages or "").strip()[:200] or None, "detail": detail, "force_ocr": bool(force_ocr),
            "extract": extract_type, "include_text": bool(include_text), "fields": wanted, "codes": bool(codes),
            "split": bool(split), "engine": reader, "task": task, "marks": bool(find_marks), "model": model}


def recognise(data: bytes, options: dict, max_pages: int) -> dict:
    """Read the chosen pages of an image or PDF."""
    reader = options.get("engine")
    glm = reader in VISION  # a vision model reads the page
    if glm and not vision.available(reader):
        raise ApiError(503, "reader_unavailable",
                       "the vision reader is not available: the model server on this machine is not answering, or "
                       + (f"its model is not installed (ollama pull {get_settings().vlm_model})" if reader == "glm"
                          else "its model is not installed (./scripts/get_vision_model.sh)"))
    if not glm and not engine.available():
        raise ApiError(503, "engine_unavailable", "the OCR engine is not loaded on this server")
    script = options.get("engine") if options.get("engine") in ("detect", "jawi") + tuple(scripts.SCRIPTS) else None
    if script == "jawi" and not jawi.available():
        raise ApiError(503, "reader_unavailable", "the Jawi reader is not available: its model file is missing from models/jawi")
    if script in scripts.SCRIPTS and not scripts.available(script):
        raise ApiError(503, "reader_unavailable",
                       f"the {script} reader is not available: its model could not be fetched (run scripts/get_models.sh)")
    started = time.monotonic()
    with Document(data) as doc:
        numbers = parse_pages(options.get("pages"), doc.page_count)
        if options.get("first_pages") and not options.get("pages"):
            numbers = numbers[:max_pages]  # a long file sent to be named: its first pages say what it is
        if len(numbers) > max_pages:
            raise ApiError(422, "too_many_pages",
                           f"{len(numbers)} pages asked for, the limit here is {max_pages}; "
                           "use the 'pages' option, or POST /v1/jobs for long documents")
        if glm and doc.kind in ("docx", "xlsx"):
            raise ApiError(422, "bad_engine", "a Word or Excel file is read from its own text: leave the engine out")
        pages = []
        seen = []  # every page with its lines, whatever detail was asked for: the document is named from them
        looked = 0  # text pages whose pictures were read as well
        for n in numbers:
            placed = None  # the standard reader's lines of a page a vision model read
            # the stored text's lines are always taken: the document is named from them, whatever detail was
            # asked for (they go into the answer only when detail is "lines", below)
            page = doc.page(n, use_text_layer=not options.get("force_ocr") and not glm, with_lines=True)
            out: dict = {"page": n, "width": page.width, "height": page.height}
            if glm:  # the vision model reads the picture: whole-page text, no positions or confidence
                out.update(source=reader, text=vision.read(page.image, options.get("task") or "text", reader), confidence=None,
                           quality=engine.quality(page.image))
                lines: list[dict] = []
                task = options.get("task") or "text"
                if task == "text" and "<table" not in out["text"] and engine.available():
                    # a vision model can skip a heading or small print: what the standard reader
                    # read clearly and the model left out is put in
                    placed = engine.read(page.image)
                    out["text"], added = gaps.fill(out["text"], placed)
                    if added:
                        out["added_lines"] = added
                elif task == "table" and engine.available():
                    # the model writes out the table only: what else stands on the page is listed beside it
                    outside = gaps.beside(out["text"], engine.read(page.image))
                    if outside:
                        out["other_lines"] = outside
            elif page.text_layer is not None:
                out.update(source="text_layer", text=page.text_layer, confidence=None)
                lines = page.text_lines or []
                if looked < get_settings().picture_text_pages and engine.available() and doc.kind == "pdf":
                    found = doc.pictures(n)  # words that are part of a picture are not in the stored text
                    if found is not None:
                        picture, left, top, per_point = found
                        looked += 1
                        out["text"], added = gaps.fill(out["text"], engine.read(picture))
                        for a in added:  # positions on the page in points, as the stored text's are
                            a["box"] = [[round(left + x / per_point, 1), round(top + y / per_point, 1)] for x, y in a["box"]]
                        if added:
                            out["added_lines"] = added
                            if page.text_lines is not None:
                                lines = lines + [{**a, "added": True} for a in added]
            else:
                # told it is a card, and asked for its text only: its lines are looked for on a smaller copy
                as_card = engine.read_card(page.image) if not script and not options.get("extract") \
                    and hints.is_card(options.get("hint")) else None
                if as_card is not None:
                    out["read_as"] = "card"
                got = as_card
                if got is None:
                    # a large photo: its lines are looked for on a smaller copy, and read from the photo itself
                    with engine.lines_on_a_copy(page.image) if doc.kind == "image" else contextlib.nullcontext():
                        got = engine.read_upright(page.image, script)
                lines, upright, turned = got
                if turned:  # the page lay on its side: positions are given on the page turned upright
                    page.image = upright
                    out.update(width=upright.shape[1], height=upright.shape[0], rotated=turned)
                if options.get("extract") in ("order", "auto") and as_card is None and orders.is_slip(lines):
                    # an order slip read by position, and only such a page: a row crossed off whole by a pen is read
                    # again, and a row of the list holding print that nothing was read of is told to the slip's reader
                    # (lost_rows), which fails a check for it. The text and lines of any other paper stay as read.
                    lines, lost = lists.slip_rows(page.image, lines)
                    if lost:
                        out["lost_rows"] = lost
                conf = round(sum(ln["confidence"] for ln in lines) / len(lines), 4) if lines else None
                out.update(source="ocr", text=engine.layout_text(lines), confidence=conf,
                           quality=engine.quality(page.image))
            # a vision model gives no places: the document is then named from the standard reader's lines of
            # the same picture, where it was read for the words the model left out
            seen.append({"page": n, "width": out["width"], "height": out["height"], "lines": placed if glm and placed else lines,
                         "text": out["text"]})
            if options.get("detail", "lines") == "lines":
                out["lines"] = lines
            want_codes = options.get("codes")
            if want_codes == "some":  # extraction: every picture, and where a text PDF usually carries its code
                want_codes = page.image is not None or n in numbers[:2] or n == numbers[-1]
            office = doc.kind in ("docx", "xlsx")  # no picture to look at: only its own text
            if office:
                out["source"] = "document"
            if want_codes and not office:
                image = page.image if page.image is not None else doc.page(n, use_text_layer=False).image
                scale = page.width / image.shape[1]  # a text page is measured in points, its picture in pixels
                out["codes"] = [{**c, "box": [[round(x * scale, 1), round(y * scale, 1)] for x, y in c["box"]]}
                                for c in codes.find(image)]
            if page.image is not None and any(ln.get("struck") or ln["text"][:1].isdigit() for ln in lines) and (
                    options.get("extract") == "order" or (options.get("extract") == "auto" and extract.may_be_order(out["text"]))):
                # for an order list: which rows are ticked, in a typed [ ] or a drawn square at the row's end. Only a
                # page that may be one is looked at: the search is of no use to any other paper
                out["list_marks"] = lists.brackets(page.image, lines) + lists.boxes(page.image, lines)
            if (options.get("marks") or options.get("preview")) and not office:
                image = page.image if page.image is not None else doc.page(n, use_text_layer=False).image
                scale = out["width"] / image.shape[1]

                def to_page(box: list) -> list:
                    return [[round(x * scale, 1), round(y * scale, 1)] for x, y in box]
                if options.get("marks"):
                    seen_lines = lines if page.image is not None else []  # a text page's lines are in points, not pixels
                    out["checkboxes"] = [{**{k: v for k, v in c.items() if k != "row"}, "box": to_page(c["box"])} for c in
                                         marks.checkboxes(image, seen_lines) + lists.brackets(image, seen_lines)] \
                        if page.image is not None else []
                    out["stamps"] = [{**st, "box": to_page(st["box"])} for st in marks.stamps(image)]
                    if signatures.available():
                        out["signatures"] = [{**sg, "box": to_page(sg["box"])} for sg in signatures.find(image)]
                if options.get("preview") and len(pages) < 3:  # the console's review view: the page as it was read
                    import base64
                    import cv2
                    side = 1400 / max(image.shape[:2])
                    small = cv2.resize(image, None, fx=side, fy=side, interpolation=cv2.INTER_AREA) if side < 1 else image
                    ok, jpeg = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 80])
                    out["preview"] = "data:image/jpeg;base64," + base64.b64encode(jpeg.tobytes()).decode() if ok else None
            pages.append(out)
        named = None if glm and options.get("task") in ("table", "formula", "seal", "chart") else extract.identify(
            seen, [engine.layout_columns(p["lines"]) if p["lines"] else p["text"] for p in seen])
        layout = extract.layout_of(named, seen)
        return {
            **({"naming_pages": seen} if options.get("naming_pages") else {}),  # for extract_fields only, which takes it out
            # what kind of document this is, worked out from the reading itself (None: not recognised)
            "document_type": named,
            "document_label": extract.label(named),
            # which version or layout of that kind, where the page shows it (None: it does not, or the kind has one only)
            "document_layout": layout,
            "document_layout_label": extract.layout_label(named, layout),
            "engine": vision.model(reader) if glm else engine.NAME + "+" + (jawi.NAME if script == "jawi" else "scripts" if script == "detect" else scripts.name(script)) if script
            else engine.NAME,
            "kind": doc.kind,
            "file": doc.info(),
            "page_count": doc.page_count,
            "pages": pages,
            "text": "\n\n".join(p["text"] for p in pages),
            "duration_ms": int((time.monotonic() - started) * 1000),
        }


def table_grids(data: bytes, options: dict, max_pages: int) -> dict:
    """The structure of the table on each page, merged cells included, read from the page's picture."""
    from . import tablegrid
    started = time.monotonic()
    with Document(data) as doc:
        if doc.kind in ("docx", "xlsx"):
            raise ApiError(422, "bad_type", "type=table_grid reads a table from a picture; a Word or Excel file has none")
        numbers = parse_pages(options.get("pages"), doc.page_count)
        if len(numbers) > max_pages:
            raise ApiError(422, "too_many_pages", f"{len(numbers)} pages asked for, the limit here is {max_pages}")
        found, pages, seen = [], [], []
        for n in numbers:
            page = doc.page(n, use_text_layer=False)
            lines, upright, turned = engine.read_upright(page.image)
            seen.append({"page": n, "width": upright.shape[1], "height": upright.shape[0], "lines": lines,
                         "text": engine.layout_text(lines)})
            table = tablegrid.read(upright)
            pages.append({"page": n, "width": upright.shape[1], "height": upright.shape[0], "source": "ocr",
                          "confidence": None, **({"rotated": turned} if turned else {})})
            if table:
                found.append({"page": n, **table})
        if not found:
            raise ApiError(422, "no_table", "no table was found on the page(s)")
        first = found[0]
        named = extract.identify(seen, [engine.layout_columns(p["lines"]) for p in seen])
        layout = extract.layout_of(named, seen)
        return {"document_type": "table_grid", "identified_type": named, "document_label": extract.label(named),
                "document_layout": layout, "document_layout_label": extract.layout_label(named, layout),
                "fields": {"html": first["html"], "merged_cells": first["merged_cells"], "cells": first["cells"],
                           "other_tables": found[1:], "grid": [{f"c{i + 1}": v for i, v in enumerate(row)} for row in first["grid"]]},
                "checks": [], "checks_passed": None, "not_found_in_text": [], "unreadable_dates": [], "sources": {},
                "evidence": {}, "balance_columns_swapped": 0, "truncated": False, "model": "slanet-plus",
                "model_calls": len(found), "read_by": "table_model", "engine": engine.NAME, "kind": doc.kind,
                "file": doc.info(), "page_count": doc.page_count, "pages": pages, "codes": [], "einvoice": None,
                "duration_ms": int((time.monotonic() - started) * 1000)}


def _ms(seconds: float) -> int:
    return int(seconds * 1000)


def extract_fields(data: bytes, options: dict, max_pages: int) -> dict:
    """Read the document, then have the local model turn the text into fields. With model=never the
    model is not asked: a document no reader by position can read is refused (needs_model)."""
    from . import llm
    started = time.monotonic()
    llm.start_timing()
    llm.forbid(options.get("model") == "never")
    spent: dict = {}
    try:
        return _extract_fields(data, options, max_pages, started, spent)
    except ApiError as exc:
        _time_failure(exc, started, spent)
        raise
    finally:
        llm.forbid(False)  # a job's worker thread reads the next job in the same context


def _time_failure(exc: ApiError, started: float, spent: dict) -> None:
    """Keep on a refused or failed reading how long it took, for the slow-read line (note_slow_failure)."""
    from . import llm
    timings = {"picture_ms": _ms(spent["picture"])} if "picture" in spent else {}
    timings.update(model_ms=llm.model_ms(), total_ms=_ms(time.monotonic() - started))
    exc.timings = timings


def _extract_fields(data: bytes, options: dict, max_pages: int, started: float, spent: dict) -> dict:
    from . import llm
    if options.get("extract") == "table_grid":
        out = table_grids(data, options, max_pages)
        total = _ms(time.monotonic() - started)
        out["timings"] = {"picture_ms": out["duration_ms"], "fields_ms": 0, "model_ms": 0, "total_ms": total}
        return out
    # A table and the forms this service knows (an identity card, a licence, a road tax disc ...) are read by
    # position, without the model: with the model server down they are still read, and it is asked for, and
    # found missing, only where no reader by position answers. Any other kind needs it from the start.
    by_position = (options.get("extract") or "auto") in ("table", "auto") or options.get("extract") in extract.FORMS
    if not by_position and llm.forbidden():
        raise llm.needs_model()
    if not by_position and not llm.ready():
        raise ApiError(503, "extraction_unavailable",
                       "field extraction is not available: the model server on this machine is not answering, "
                       "or the model is not installed")
    began = time.monotonic()
    ocr = recognise(data, {**options, "detail": "lines", "codes": "some", "naming_pages": True}, max_pages)
    picture = spent["picture"] = time.monotonic() - began
    fields = 0.0
    look = ocr.pop("naming_pages")  # the pages as they were looked at to name the document: with a vision reader,
    # the standard reader's lines of the same pictures. The values are read from `pages`, the reader that was asked for.
    texts = [engine.layout_columns(p["lines"]) if p["lines"] else p["text"] for p in ocr["pages"]]
    kind = options.get("extract") or "auto"
    if options.get("split"):
        documents = []
        for group in extract.split_pages(texts):
            numbers = [ocr["pages"][i]["page"] for i in group]
            began = time.monotonic()
            try:
                one = extract.run([ocr["pages"][i] for i in group], [texts[i] for i in group], kind, options.get("fields"),
                                  [look[i] for i in group])
            except ApiError as exc:  # one unreadable document does not lose the others
                one = {"error": exc.code, "message": exc.message}
            finally:
                fields += time.monotonic() - began
            documents.append(name_document({"pages": numbers, **one}, [look[i] for i in group], [texts[i] for i in group]))
        out = {"documents": documents}  # each document is named; the file as a whole is not
    else:
        began = time.monotonic()
        got = extract.run(ocr["pages"], texts, kind, options.get("fields"), look)
        fields = time.monotonic() - began
        out = name_document(got, look, texts, ocr["document_type"])
    out.update(engine=ocr["engine"], kind=ocr["kind"], page_count=ocr["page_count"], file=ocr["file"],
               pages=[{k: p.get(k) for k in ("page", "width", "height", "source", "confidence", "quality", "rotated",
                                             "checkboxes", "stamps", "signatures", "preview") if k in p}
                      for p in ocr["pages"]])
    out["codes"] = [{"page": p["page"], **c} for p in ocr["pages"] for c in p.get("codes") or []]
    out["einvoice"] = codes.einvoice(out["codes"])
    if options.get("include_text"):
        out["text"] = ocr["text"]
    out["duration_ms"] = _ms(time.monotonic() - started)
    out["timings"] = {"picture_ms": _ms(picture), "fields_ms": _ms(fields), "model_ms": llm.model_ms(),
                      "total_ms": out["duration_ms"]}
    return out


WANTS = ("identify", "read", "extract")
# what an extraction part of an answer keeps of extract.run's result; its document_type is given as `read_as`
_PART = ("fields", "checks", "checks_passed", "not_found_in_text", "unreadable_dates", "sources", "evidence",
         "balance_columns_swapped", "truncated", "model", "model_calls", "read_by")


def clean_want(values: list, sent: bool) -> tuple:
    """What a caller wants of POST /v1/analyse, in the order of WANTS. What the document is is always
    said; with nothing asked for, its fields are read too."""
    if not sent:
        return ("identify", "extract")
    unknown = [v for v in values if v not in WANTS]
    if unknown or not values:
        raise ApiError(422, "bad_want", "want takes one or more of: " + ", ".join(WANTS))
    return tuple(w for w in WANTS if w == "identify" or w in values)


def analyse(data: bytes, options: dict, asked: dict, max_pages: int) -> dict:
    """One reading of a file that says what the document is, whether it is what the caller expects,
    and, as asked for, its text and its fields. `asked`: `want` (see clean_want), `expect` (the
    kinds the document should be, or None) and `answer_by` (the moment, time.monotonic, by which
    the model's part must be in, or None).

    What the document is (`identify`) is worked out from the pages before any field is read and
    is the same whatever else is asked for, with the model there or not. The fields are read only
    where the document was not found to be something else than expected, and a part that cannot
    be had (nothing to read, the model down or too slow) is said in its place: it never loses the
    rest of the answer."""
    from . import llm
    started = time.monotonic()
    llm.start_timing()
    try:
        return _analyse(data, options, asked, max_pages, started)
    except ApiError as exc:
        _time_failure(exc, started, {})
        raise


def _analyse(data: bytes, options: dict, asked: dict, max_pages: int, started: float) -> dict:
    from . import llm
    want, expected = asked["want"], asked.get("expect")
    extracting = "extract" in want
    fields = 0.0
    # read as a file sent for extraction is: every line with its place, the codes, an order list's ticks
    ocr = recognise(data, {**options, "detail": "lines", "codes": options.get("codes") or "some", "naming_pages": True,
                           "first_pages": True, "extract": "auto" if extracting else None, "hint": None}, max_pages)
    picture = time.monotonic() - started
    look = ocr.pop("naming_pages")  # the pages as they are looked at to name the document (see extract_fields)
    named = extract.describe(look, [engine.layout_columns(p["lines"]) if p["lines"] else p["text"] for p in look], expected)
    out: dict = {"want": list(want), "identify": named}
    if extracting and named["matches_expected"] is False:
        # the document says it is something else: its fields are not read as the expected kind's
        out["extract"] = {"status": "skipped", "reason": "not_expected"}
    elif extracting:
        texts = [engine.layout_columns(p["lines"]) if p["lines"] else p["text"] for p in ocr["pages"]]
        # nothing expected: as POST /v1/extract reads a file it is told nothing about. One kind expected: as
        # that kind. Several: as the one the document was found to be, else the one a reader or the words pick
        kind = "auto" if not expected else expected[0] if len(expected) == 1 else \
            named["type"] if named["matches_expected"] else extract.choose(expected, look, texts)
        if kind is None:
            out["extract"] = {"status": "skipped", "reason": "cannot_tell_which"}
        else:
            llm.answer_by(asked.get("answer_by"))
            llm.forbid(options.get("model") == "never")
            began = time.monotonic()
            try:
                got = extract.run(ocr["pages"], texts, kind, None, look)
                out["extract"] = {"status": "done", "read_as": got["document_type"], **{k: got[k] for k in _PART}}
            except ApiError as exc:
                out["extract"] = {"status": "failed", "error": exc.code, "message": exc.message,
                                  "retryable": exc.status >= 500}  # a later try may find the model there
            except Exception as exc:  # noqa: BLE001 - a reader that broke on a page does not lose what the page is
                log.warning("the fields of a document could not be read: %s", type(exc).__name__)  # never its text
                out["extract"] = {"status": "failed", "error": "extraction_failed", "retryable": False,
                                  "message": "the fields of the document could not be read"}
            finally:
                fields = time.monotonic() - began
                llm.answer_by(None)
                llm.forbid(False)
    if "read" in want:
        # the pages as POST /v1/ocr gives them: with their lines unless only text was asked for, and with
        # their codes only where codes were asked for
        drop = {"list_marks", "lost_rows"} | ({"lines"} if options.get("detail") == "text" else set()) | \
            (set() if options.get("codes") else {"codes"})
        out["read"] = {"text": ocr["text"], "pages": [{k: v for k, v in p.items() if k not in drop} for p in ocr["pages"]]}
    out.update(engine=ocr["engine"], kind=ocr["kind"], file=ocr["file"], page_count=ocr["page_count"],
               pages_read=len(ocr["pages"]),
               pages=[{k: p.get(k) for k in ("page", "width", "height", "source", "confidence", "quality", "rotated",
                                             "checkboxes", "stamps", "signatures") if k in p} for p in ocr["pages"]])
    out["codes"] = [{"page": p["page"], **c} for p in ocr["pages"] for c in p.get("codes") or []]
    out["einvoice"] = codes.einvoice(out["codes"])
    out["duration_ms"] = _ms(time.monotonic() - started)
    out["timings"] = {"picture_ms": _ms(picture), "fields_ms": _ms(fields), "model_ms": llm.model_ms(),
                      "total_ms": out["duration_ms"]}
    return out


def note_if_slow(route: str, result: dict, asked) -> None:  # noqa: ANN001
    """The slow-read line; a fault in it never spoils the answer it is about."""
    try:
        _note_if_slow(route, result, asked)
    except Exception:  # noqa: BLE001 - only a log line
        log.warning("slow read: the line could not be written for route=%s", route)


def _note_if_slow(route: str, result: dict, asked) -> None:  # noqa: ANN001
    """One warning line for a sync reading slower than settings.slow_read_seconds: the call, the type
    asked for (`asked`: a kind name or a list of them, as checked against the catalogue), what it was
    read as and how, its pages and its timings. Never any text, value, file name or external_ref."""
    limit = get_settings().slow_read_seconds
    timings = result.get("timings") or {}
    if limit <= 0 or timings.get("total_ms", 0) <= limit * 1000:
        return
    part = result.get("extract") if "extract" in result or "identify" in result else result
    part = part if isinstance(part, dict) else {}
    documents = result.get("documents")
    def kind(value):  # noqa: ANN001, ANN202 - a name from the catalogue, never anything a page printed
        return value if value is None or value in extract.TYPES or value in NOT_A_KIND else "?"

    def how(value):  # noqa: ANN001, ANN202
        return value if value is None or value in ("labels", "model", "table", "table_model") else "?"
    if documents is not None:  # a file of several documents: each one's kind and way of reading
        read_as = [kind(d.get("document_type")) for d in documents]
        read_by = [how(d.get("read_by")) for d in documents]
        calls = sum(int(d.get("model_calls") or 0) for d in documents)
    else:
        read_as = kind(part.get("read_as", part.get("document_type")))
        read_by, calls = how(part.get("read_by")), part.get("model_calls")
    pages = result.get("pages_read", len(result.get("pages") or []))
    asked = ",".join(kind(a) for a in asked) if isinstance(asked, (list, tuple)) else kind(asked)
    timed = {k: int(timings[k]) for k in ("picture_ms", "fields_ms", "model_ms", "total_ms") if k in timings}
    failed = part.get("error") if part.get("status") == "failed" else None  # analyse: the fields could not be had
    log.warning("slow read: route=%s type=%s read_as=%s read_by=%s model_calls=%s pages=%s timings=%s%s",
                route, asked, read_as, read_by, calls, pages, timed, f" error={_code(failed)}" if failed else "")


def _code(value) -> str:  # noqa: ANN001 - an error code is a word of ours; anything else is not written out
    return value if isinstance(value, str) and value.replace("_", "").isalnum() and len(value) <= 40 else "?"


def note_slow_failure(route: str, exc: ApiError, asked, elapsed: float) -> None:  # noqa: ANN001
    """The slow-read line of a reading that ended in an error (a model that was too slow, needs_model ...):
    the call, the type asked for, the error code and how long it took. Never the message, a text or a value."""
    try:
        limit = get_settings().slow_read_seconds
        timings = dict(getattr(exc, "timings", None) or {})
        timings.setdefault("total_ms", _ms(elapsed))
        if limit <= 0 or timings["total_ms"] <= limit * 1000:
            return
        def kind(value):  # noqa: ANN001, ANN202
            return value if value is None or value in extract.TYPES or value in NOT_A_KIND else "?"
        asked = ",".join(kind(a) for a in asked) if isinstance(asked, (list, tuple)) else kind(asked)
        timed = {k: int(timings[k]) for k in ("picture_ms", "model_ms", "total_ms") if k in timings}
        log.warning("slow read: route=%s type=%s error=%s status=%s timings=%s",
                    route, asked, _code(exc.code), int(exc.status), timed)
    except Exception:  # noqa: BLE001 - only a log line
        log.warning("slow read: the line could not be written for route=%s", route)


# values of `document_type` that are no kind of document: the `type` values that say how to read one, and
# "other", which the sales reader answers for a paper that is none of the sales kinds
NOT_A_KIND = ("custom", "table", "table_grid", "other")
_UNSET = object()


def name_document(doc: dict, pages: list, texts: list, identified=_UNSET) -> dict:  # noqa: ANN001
    """Give an extracted document its name. `document_type` stays what it always was: the kind its
    fields were read as. The document's name is the form the pages show it to be; else the kind
    its fields were read as; else the kind its heading names. Where the name is not
    `document_type` (a type that is a way of reading, a form read as something else, an extraction
    that failed), it is given as `identified_type`; `document_label` says it as people do.

    `document_layout` says which version or layout of the named kind the document is, where the
    pages themselves show it (extract.layout_of); `document_layout_label` says it as people do."""
    read_as = doc.get("document_type")
    read_as = None if read_as in NOT_A_KIND else read_as
    # a form is what it is, whatever it was read as, unless a page in front of it names itself by its heading
    form, _ = extract.name_form(pages, texts)
    kind = form or read_as or (extract.identify(pages, texts) if identified is _UNSET else identified)
    if kind != doc.get("document_type"):
        doc["identified_type"] = kind
    doc["document_label"] = extract.label(kind)
    layout = extract.layout_of(kind, pages)
    doc["document_layout"] = layout
    doc["document_layout_label"] = extract.layout_label(kind, layout)
    return doc


def kind_of(doc: dict) -> Optional[str]:
    """The kind of document a result (or one document of a file that held several) was found to be."""
    return doc["identified_type"] if "identified_type" in doc else doc.get("document_type")


def run(data: bytes, options: dict, max_pages: int) -> dict:
    """Plain reading, or reading plus field extraction when the options ask for it."""
    return extract_fields(data, options, max_pages) if options.get("extract") else recognise(data, options, max_pages)


def _fingerprint(doc: dict) -> Optional[str]:
    """What identifies a sales document whatever file it arrives in: who issued it, its number and its total."""
    f = doc.get("fields") or {}
    if doc.get("document_type") not in extract.SALE_TYPES or not f.get("document_number") or f.get("total") is None:
        return None
    parts = (doc["document_type"], re.sub(r"\W", "", str(f.get("supplier_name") or "").lower()),
             re.sub(r"\W", "", str(f["document_number"]).lower()), f"{f['total']:.2f}")
    return crypto.sha256_hex("|".join(parts))


def note_duplicates(db: Session, client_id: str, data: bytes, result: dict, remember: bool = True) -> None:
    """Add to the answer whether this client has sent the same file, or the same
    document in another file, before. Only hashes are remembered; with `remember` off this
    sending is not (a file whose reading failed is sent again, and is then no duplicate)."""
    days = get_settings().duplicate_days
    if days <= 0:
        return

    def seen(kind: str, digest: Optional[str]) -> Optional[str]:
        if digest is None:
            return None
        first = db.scalar(select(Seen.at).where(Seen.client_id == client_id, Seen.kind == kind, Seen.digest == digest)
                          .order_by(Seen.at).limit(1))
        if first is None and remember:
            db.add(Seen(client_id=client_id, kind=kind, digest=digest))
        return first.isoformat() + "Z" if first else None

    file_seen = seen("file", crypto.sha256_hex(data))
    documents = result.get("documents") or ([result] if "fields" in result else [])
    for doc in documents:
        doc["duplicate"] = {"same_document_first_seen": seen("content", _fingerprint(doc))}
    result["duplicate_file_first_seen"] = file_seen


def correction_key(document_type: str, field: str, original) -> str:  # noqa: ANN001
    return crypto.sha256_hex("|".join((document_type, field, " ".join(str(original).lower().split()))))


def apply_corrections(db: Session, client_id: str, result: dict) -> None:
    """Put right the misreadings this client has corrected before: a text field whose value is one
    it reported is replaced by what it said the value should be. Numbers and dates are never
    replaced, since the same wrong number does not mean the same right one."""
    for doc in result.get("documents") or ([result] if "fields" in result else []):
        fields, kind, changed = doc.get("fields") or {}, doc.get("document_type") or "", {}
        for name, value in fields.items():
            if not isinstance(value, str) or "date" in name:
                continue
            row = db.scalar(select(Correction).where(Correction.client_id == client_id,
                                                     Correction.match == correction_key(kind, name, value))
                            .order_by(Correction.at.desc()).limit(1))
            if row is not None and row.detail.get("corrected") != value:
                changed[name] = {"from": value, "to": row.detail["corrected"]}
                fields[name] = row.detail["corrected"]
        doc["corrected_from_memory"] = changed


def record_usage(db: Session, client_id: str, kind: str, ok: bool, pages: int, size: int, ms: int) -> None:
    db.add(Usage(client_id=client_id, kind=kind, ok=ok, pages=pages, size_bytes=size, duration_ms=ms))


def record_document(db: Session, client_id: str, kind: str, result: dict, job_id: Optional[str] = None,
                    external_ref: Optional[str] = None, data: Optional[bytes] = None) -> list:
    """The record of a document read: its kind by name, never its content. A file that held
    several documents gets a line for each. A line that cannot be written is given up: the
    reading, its usage row and the job are never lost to the record. With `data`, the file is
    kept for the owner to look at (app/copies.py: encrypted, 7 days at most). Returns the lines' ids."""
    if external_ref is not None:  # half a surrogate pair (a reference cut inside an emoji) cannot be stored
        external_ref = external_ref.encode("utf-8", "replace").decode("utf-8")[:200]
    ids = []
    try:
        with db.begin_nested():  # a savepoint: only the lines are undone when they cannot be written
            for doc in result.get("documents") or [result]:
                ids.append("doc_" + secrets.token_hex(12))
                db.add(DocumentRecord(public_id=ids[-1], client_id=client_id, kind=kind,
                                      job_id=job_id, external_ref=external_ref, document_type=kind_of(doc),
                                      pages=len(doc.get("pages") or [])))
    except Exception:  # noqa: BLE001 - the record never fails a reading
        log.warning("the record of a document read could not be written", exc_info=True)
        return []
    if data is not None:
        copies.keep(db, "document", ids, client_id, data)  # never raises
    return ids


def document_out(row: DocumentRecord) -> dict:
    return {"id": row.public_id, "at": row.at.isoformat() + "Z", "how": row.kind, "job_id": row.job_id,
            "external_ref": row.external_ref, "document_type": row.document_type,
            "document_label": extract.label(row.document_type) or "Not recognised", "pages": row.pages}


# --- job queue -----------------------------------------------------------------
_queue: "queue.Queue[Optional[str]]" = queue.Queue()
_stop = threading.Event()
_worker: Optional[threading.Thread] = None


def queue_length() -> int:
    return _queue.qsize()


def enqueue(job_id: str) -> None:
    _queue.put(job_id)


def _when_free(write):  # noqa: ANN001, ANN202
    """Run a job's write to the database, waiting and trying again while no connection comes free
    (a burst of uploads to read now may hold them all for a while): a job is never left half done
    for want of a connection."""
    from sqlalchemy.exc import TimeoutError as PoolTimeout
    for wait in (2, 5, 10, 20, 30, None):
        try:
            return write()
        except PoolTimeout:
            if wait is None:
                raise
            log.warning("no database connection came free for a job; trying again in %s s", wait)
            time.sleep(wait)


def process(job_id: str) -> None:
    def begin():  # noqa: ANN202
        with session_scope() as db:
            job = db.get(Job, job_id)
            if job is None or job.status not in ("queued", "processing"):
                return None
            job.status = "processing"
            return dict(job.options or {}), job.client_id, job.size_bytes
    begun = _when_free(begin)
    if begun is None:
        return
    options, client_id, size = begun
    started = time.monotonic()
    result, error, data = None, None, None
    try:
        data = storage.load(job_id)
        result = run(data, options, get_settings().max_pages)
    except ApiError as exc:
        error = (exc.code, exc.message)
    except FileNotFoundError:
        error = ("file_missing", "the uploaded file is no longer on the server")
    except Exception:  # noqa: BLE001
        log.exception("job %s failed", job_id)
        error = ("internal_error", "the document could not be read")
    _when_free(lambda: _finish(job_id, options, client_id, size, started, result, error, data))


def _finish(job_id: str, options: dict, client_id: str, size: int, started: float, result, error, data) -> None:  # noqa: ANN001
    """A job's outcome, written in one go (and so tried again whole when no connection came free)."""
    with session_scope() as db:
        job = db.get(Job, job_id)
        if job is None:  # deleted by the client while it was being read
            storage.delete(job_id)
            return
        job.completed_at = utcnow()
        if error:
            job.status, job.error, job.error_message = "failed", error[0], error[1][:300]
        else:
            if data is not None:
                apply_corrections(db, client_id, result)
                note_duplicates(db, client_id, data, result)
            job.status, job.result, job.pages = "completed", result, len(result["pages"])
            record_document(db, client_id, "job", result, job_id, job.external_ref, data=data)
        record_usage(db, client_id, "job", error is None, job.pages or 0, size,
                     int((time.monotonic() - started) * 1000))
        storage.delete(job_id)
        client = db.get(ApiClient, client_id)
        db.flush()
        if client is not None:
            # a route takes the jobs whose fields were read as its kind; a job read plainly is announced at
            # the client's usual webhook, as it was before a plain reading was given a name
            routes = {r.kind: r.url for r in db.scalars(select(Route).where(Route.client_id == client_id))} \
                if options.get("extract") else None
            webhooks.notify(job, client, routes)


def _work() -> None:
    while not _stop.is_set():
        job_id = _queue.get()
        if job_id is None:
            break
        try:
            process(job_id)
        except Exception:  # noqa: BLE001
            log.exception("job %s could not be finished", job_id)


def housekeeping() -> None:
    """Delete stored results once the retention period is over, and old lines of the record of
    documents read (and of the authenticity checks) when a time is set for them. Copies of files
    kept for the owner are destroyed when due (7 days at most), and with their lines."""
    kept = get_settings().record_days
    if kept > 0:
        with session_scope() as db:
            db.execute(delete(DocumentRecord).where(DocumentRecord.at < utcnow() - timedelta(days=kept)))
            db.execute(delete(AuthenticityCheck).where(AuthenticityCheck.at < utcnow() - timedelta(days=kept)))
    try:
        copies.housekeeping()
    except Exception:  # noqa: BLE001 - the rest of the housekeeping still runs; the next round tries again
        log.exception("destroying audit copies failed")
    days = get_settings().retention_days
    if days <= 0:
        return
    with session_scope() as db:
        old = db.scalars(select(Job).where(Job.completed_at < utcnow() - timedelta(days=days),
                                           Job.result_purged.is_(False)))
        for job in old:
            job.result, job.result_purged = None, True
            storage.delete(job.id)
    with session_scope() as db:
        db.execute(delete(Seen).where(Seen.at < utcnow() - timedelta(days=max(get_settings().duplicate_days, 1))))


def _keep_house() -> None:
    while not _stop.is_set():
        try:
            housekeeping()
        except Exception:  # noqa: BLE001
            log.exception("housekeeping failed")
        _stop.wait(600)


def start() -> None:
    """Start the worker, and pick up jobs a restart interrupted."""
    global _worker
    _stop.clear()
    with session_scope() as db:
        waiting = db.scalars(select(Job.id).where(Job.status.in_(("queued", "processing")))
                             .order_by(Job.created_at)).all()
    for job_id in waiting:
        enqueue(job_id)
    for n in range(max(1, get_settings().workers)):
        _worker = threading.Thread(target=_work, daemon=True, name=f"ocr-worker-{n + 1}")
        _worker.start()
    if get_settings().alert_webhook:
        threading.Thread(target=_watch, daemon=True, name="ocr-alerts").start()
    threading.Thread(target=_keep_house, daemon=True, name="ocr-housekeeping").start()


def last_backup() -> Optional[datetime]:
    """When scripts/backup.sh last finished (it leaves the time in the data folder), or None."""
    try:
        text = (Path(get_settings().data_dir) / "last_backup").read_text().strip()
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
    except (OSError, ValueError):
        return None


def problems() -> dict:
    """What is wrong right now, by name. Empty when all is well."""
    import shutil
    from . import llm
    s = get_settings()
    found = {}
    if not engine.available():
        found["reader"] = "the OCR engine is not loaded"
    if s.llm_url and not llm.ready(max_age=0):
        found["extraction"] = "the model server is not answering, or the extraction model is not installed"
    try:
        free = shutil.disk_usage(s.data_dir).free / 1e9
        if free < s.alert_disk_gb:
            found["disk"] = f"only {free:.1f} GB free where the data is kept"
    except OSError:
        found["disk"] = "the data folder cannot be read"
    last = last_backup()
    if (Path(s.data_dir) / "backup_scheduled").exists() and (last is None or utcnow() - last > timedelta(hours=36)):
        found["backup"] = "the nightly backup has not run for more than a day" if last else "the nightly backup has never run"
    with session_scope() as db:
        oldest = db.scalar(select(Job.created_at).where(Job.status.in_(("queued", "processing")))
                           .order_by(Job.created_at).limit(1))
    if oldest is not None and utcnow() - oldest > timedelta(hours=1):
        found["queue"] = "a document has been waiting for more than an hour"
    return found


def _watch() -> None:
    """Tell the alert address when something stops working and when it works again. The message
    names the problem only; it never carries document content."""
    import httpx
    known: dict = {}
    while not _stop.wait(60):
        try:
            now = problems()
            for name in set(now) | set(known):
                if (name in now) != (name in known):
                    body = {"service": "get.ocr", "problem": name, "state": "failing" if name in now else "recovered",
                            "detail": now.get(name) or known.get(name),
                            "text": f"get.ocr: {name} " + ("is failing: " + now[name] if name in now else "has recovered")}
                    httpx.post(get_settings().alert_webhook, json=body, timeout=10)
            known = now
        except Exception:  # noqa: BLE001
            log.exception("the alert check failed")


def stop() -> None:
    _stop.set()
    for _ in range(max(1, get_settings().workers)):
        _queue.put(None)
