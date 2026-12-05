"""The language model that turns read text into fields. It runs on this machine
(Ollama by default); nothing is sent anywhere else."""
from __future__ import annotations

import contextvars
import json
import threading
import time

import httpx

from typing import Optional

from .config import get_settings
from .errors import ApiError

_model = contextvars.ContextVar("extraction_model", default=None)  # set for one request to try another model


def current_model() -> str:
    return _model.get() or get_settings().llm_model


def use_model(name: Optional[str]) -> None:
    """Have the extraction calls of this request use another installed model (the console's Try it and
    the accuracy script use this to compare models)."""
    _model.set((name or "").strip()[:80] or None)


_lock = threading.Lock()  # one request at a time: a local model uses the whole machine
# the moment (time.monotonic) by which this request's answers from the model must be in: None for no limit of its own
_deadline = contextvars.ContextVar("extraction_deadline", default=None)


def answer_by(moment: Optional[float]) -> None:
    """Give the extraction calls of this request until `moment` (time.monotonic), the wait for another
    request's turn at the model included. Past it the model is not asked, and one that is still writing
    is given up: both end as `extraction_timeout`."""
    _deadline.set(moment)


def time_left() -> Optional[float]:
    """The seconds this request's extraction calls still have; None where no moment was set."""
    moment = _deadline.get()
    return None if moment is None else moment - time.monotonic()


# model=never: this request's reading may not ask the model at all (a form kind is then read by position or not at all)
_forbidden = contextvars.ContextVar("extraction_forbidden", default=False)
NEEDS_MODEL = "this document could not be read by position; send it again without model=never to let the model read it"


def forbid(on: bool) -> None:
    """Forbid (or allow again) every call to the model for the rest of this request."""
    _forbidden.set(bool(on))


def forbidden() -> bool:
    return _forbidden.get()


def needs_model() -> ApiError:
    return ApiError(422, "needs_model", NEEDS_MODEL)


# the seconds this request has spent in chat_json, the wait for the model's turn included. A list, so that a copy
# of the context (a thread pool's) adds to the same count
_spent = contextvars.ContextVar("extraction_spent", default=None)


def start_timing() -> None:
    """Count the time spent with the model from zero for this request."""
    _spent.set([0.0])


def model_ms() -> int:
    """The milliseconds this request has spent with the model since start_timing (0 if it was not called)."""
    spent = _spent.get()
    return int(spent[0] * 1000) if spent else 0


_status: tuple[float, bool] = (0.0, False)


def _base() -> str:
    return get_settings().llm_url.rstrip("/")


def ready(max_age: float = 30.0) -> bool:
    """Is the model server answering and the configured model installed? Cached briefly."""
    global _status
    s = get_settings()
    if not s.llm_url:
        return False
    if time.monotonic() - _status[0] < max_age and _status[0]:
        return _status[1]
    ok = False
    try:
        if s.llm_api == "ollama":
            names = [m.get("name", "") for m in httpx.get(_base() + "/api/tags", timeout=2).json().get("models", [])]
            want = s.llm_model if ":" in s.llm_model else s.llm_model + ":latest"
            ok = want in names
        else:
            ok = s.llm_model in [m.get("id") for m in httpx.get(_base() + "/models", timeout=2).json().get("data", [])]
    except Exception:  # noqa: BLE001 - not running, wrong address, not JSON
        ok = False
    _status = (time.monotonic(), ok)
    return ok


_vision_status: dict = {}  # model name -> (when it was looked for, whether it is installed)


def vision_ready(model: Optional[str] = None, max_age: float = 30.0) -> bool:
    """Is a vision reader's model installed on the model server? Ollama only. Cached briefly."""
    s = get_settings()
    model = model or s.vlm_model
    if not s.llm_url or not model or s.llm_api != "ollama":
        return False
    checked, ok = _vision_status.get(model, (0.0, False))
    if checked and time.monotonic() - checked < max_age:
        return ok
    try:
        names = [m.get("name", "") for m in httpx.get(_base() + "/api/tags", timeout=2).json().get("models", [])]
        ok = (model if ":" in model else model + ":latest") in names
    except Exception:  # noqa: BLE001
        ok = False
    _vision_status[model] = (time.monotonic(), ok)
    return ok


def read_image(prompt: str, image: bytes, model: Optional[str] = None) -> str:
    """What a vision model answers for one picture (JPEG or PNG bytes). The picture goes to the
    model server on this machine as base64, in the message's `images`, as Ollama's chat API takes it."""
    import base64
    s = get_settings()
    model = model or s.vlm_model
    body = {"model": model, "stream": False, "keep_alive": "30m",
            "messages": [{"role": "user", "content": prompt, "images": [base64.b64encode(image).decode()]}],
            "options": {"temperature": 0, "num_predict": s.vlm_max_tokens}}
    try:
        with _lock:
            r = httpx.post(_base() + "/api/chat", json=body, timeout=s.vlm_timeout_seconds)
    except httpx.TimeoutException as exc:
        raise ApiError(504, "reader_timeout", "the vision reader took too long on a page") from exc
    except httpx.HTTPError as exc:
        raise ApiError(503, "reader_unavailable", "the model server on this machine is not answering") from exc
    if r.status_code == 404:
        raise ApiError(503, "reader_unavailable", f"the model '{model}' is not installed on the model server")
    if r.status_code >= 300:
        raise ApiError(503, "reader_unavailable", f"the model server answered HTTP {r.status_code}")
    try:
        return str(r.json()["message"]["content"])
    except (ValueError, KeyError, TypeError) as exc:
        raise ApiError(502, "reader_failed", "the vision reader did not answer with text") from exc


def chat_json(system: str, user: str, schema: dict) -> dict:
    """One answer from the model as JSON that follows `schema`. Refused (needs_model) where this request
    forbade the model, before any wait for its turn."""
    if _forbidden.get():
        raise needs_model()
    began = time.monotonic()
    try:
        return _chat_json(system, user, schema)
    finally:
        spent = _spent.get()
        if spent is not None:
            spent[0] += time.monotonic() - began


def _chat_json(system: str, user: str, schema: dict) -> dict:
    s = get_settings()
    if not s.llm_url:
        raise ApiError(503, "extraction_unavailable", "field extraction is turned off on this server (OCR_LLM_URL)")
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    if s.llm_api == "ollama":
        url = _base() + "/api/chat"
        body = {"model": current_model(), "messages": messages, "stream": False, "format": schema, "keep_alive": "30m",
                "options": {"temperature": 0, "num_ctx": s.llm_context}}
    else:
        url = _base() + "/chat/completions"
        body = {"model": current_model(), "messages": messages, "temperature": 0,
                "response_format": {"type": "json_schema",
                                    "json_schema": {"name": "extraction", "schema": schema, "strict": True}}}
    too_long = ApiError(504, "extraction_timeout", "the model took too long; try fewer pages or queue a job")
    left = time_left()
    # the model takes one request at a time: with a moment to answer by, the wait for its turn counts too
    if left is not None and (left <= 0 or not _lock.acquire(timeout=left)):
        raise too_long
    if left is None:
        _lock.acquire()
    try:
        left = time_left()
        if left is not None and left <= 0:
            raise too_long
        r = httpx.post(url, json=body, timeout=s.llm_timeout_seconds if left is None else min(s.llm_timeout_seconds, left))
    except httpx.TimeoutException as exc:
        raise too_long from exc
    except httpx.HTTPError as exc:
        raise ApiError(503, "extraction_unavailable", "the model server on this machine is not answering") from exc
    finally:
        _lock.release()
    if r.status_code == 404:
        raise ApiError(503, "extraction_unavailable", f"the model '{current_model()}' is not installed on the model server")
    if r.status_code >= 300:
        raise ApiError(503, "extraction_unavailable", f"the model server answered HTTP {r.status_code}")
    try:
        data = r.json()
        content = data["message"]["content"] if s.llm_api == "ollama" else data["choices"][0]["message"]["content"]
        out = json.loads(content)
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ApiError(502, "extraction_failed", "the model did not answer with usable JSON") from exc
    if not isinstance(out, dict):
        raise ApiError(502, "extraction_failed", "the model did not answer with usable JSON")
    return out
