"""How long each step of a reading took (timings), the warning line a slow reading leaves, and
model=never, which keeps the language model out of a call. Every paper here is made up."""
import base64
import json
import logging
import time

import pytest

from app import extract, llm, service
from app.config import get_settings
from app.errors import ApiError
from tests import synth
from tests.test_analyse import CARD, CERTIFICATE, LETTER, analysed, send  # noqa: F401 - a fixture
from tests.test_hints import photo
from tests.test_naming import cells

KEYS = ["picture_ms", "fields_ms", "model_ms", "total_ms"]
SLACK_MS = 5  # each step is cut to whole milliseconds on its own


def sane(timings):
    assert sorted(timings) == sorted(KEYS) and all(isinstance(v, int) and v >= 0 for v in timings.values())
    assert timings["picture_ms"] + timings["fields_ms"] <= timings["total_ms"] + SLACK_MS
    assert timings["model_ms"] <= timings["fields_ms"] + SLACK_MS


@pytest.fixture
def no_model(monkeypatch):
    """The model server is there, and any call that reaches it fails the test."""
    def post(*a, **k):
        raise AssertionError("the model was asked")
    monkeypatch.setattr(llm, "ready", lambda *a, **k: True)
    monkeypatch.setattr(llm.httpx, "post", post)


@pytest.fixture
def slow_model(monkeypatch):
    """A model server that takes 50 ms to answer `answers` in turn (Ollama's shape)."""
    answers = []

    class Answer:
        status_code = 200

        def __init__(self, content):
            self.content = content

        def json(self):
            return {"message": {"content": json.dumps(self.content)}}

    def post(url, json=None, timeout=None):  # noqa: A002
        time.sleep(0.05)
        return Answer(answers.pop(0))
    monkeypatch.setattr(llm, "ready", lambda *a, **k: True)
    monkeypatch.setattr(llm.httpx, "post", post)
    return answers


def extract_now(client, key, picture, name="d.jpg", **data):
    return client.post("/v1/extract", files={"file": (name, picture, "image/jpeg")}, data=data, headers=key)


# --- timings ---------------------------------------------------------------------------------------
def test_a_mykad_read_by_position_says_how_long_each_step_took(client, api_key, need_engine, no_model):
    r = extract_now(client, api_key, photo(), type="mykad")
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["document_type"], body["read_by"], body["model_calls"]) == ("mykad", "labels", 0)
    sane(body["timings"])
    assert body["timings"]["model_ms"] == 0 and body["timings"]["total_ms"] == body["duration_ms"]
    assert body["timings"]["picture_ms"] > 0  # the picture was read


def test_model_never_still_reads_a_mykad_by_position(client, api_key, need_engine, no_model):
    for sent in ({"type": "mykad", "model": "never"}, {"model": "NEVER"}):  # told what it is, or found by its form
        r = extract_now(client, api_key, photo(), **sent)
        assert r.status_code == 200, r.text
        body = r.json()
        assert (body["document_type"], body["read_by"], body["model_calls"]) == ("mykad", "labels", 0)
        assert body["fields"]["id_number"] == "850412-10-5759" and body["timings"]["model_ms"] == 0
    assert not llm.forbidden()  # not left standing for the next request on the thread


def test_the_time_spent_with_the_model_is_counted(analysed, slow_model):  # noqa: F811
    slow_model.append({"card_number": "EH123456", "holder_name": "TAN MEI LING"})
    out = analysed(cells(CARD), expect=["driver_card"])
    assert out["extract"]["status"] == "done" and out["extract"]["read_by"] == "model" and out["extract"]["model_calls"] >= 1
    assert list(out)[-2:] == ["duration_ms", "timings"]
    sane(out["timings"])
    assert out["timings"]["model_ms"] >= 50 and out["timings"]["total_ms"] == out["duration_ms"]
    # read by position: no time with the model, and none carried over from the reading before
    form = analysed(cells(CERTIFICATE), expect=["vehicle_registration"])
    assert form["extract"]["read_by"] == "labels" and form["timings"]["model_ms"] == 0
    sane(form["timings"])
    named = analysed(cells(CARD), want=("identify",))  # nothing to extract: no time for it
    assert named["timings"]["fields_ms"] == 0 and named["timings"]["model_ms"] == 0


def test_the_wait_for_the_models_turn_is_counted_as_model_time(monkeypatch, slow_model):
    slow_model.append({"a": 1})
    llm.start_timing()
    assert llm._lock.acquire(timeout=1)
    import threading
    threading.Timer(0.1, llm._lock.release).start()  # another request has the model for a tenth of a second
    assert llm.chat_json("s", "u", {}) == {"a": 1}
    assert llm.model_ms() >= 140  # the wait and the answer


# --- model=never -----------------------------------------------------------------------------------
def test_model_never_refuses_a_page_only_the_model_could_read_without_asking_it(client, api_key, need_engine, no_model):
    letter = synth.image_bytes(LETTER, "JPEG")
    for sent in ({"model": "never"}, {"model": "never", "type": "invoice"}, {"model": "never", "type": "driver_card"}):
        r = extract_now(client, api_key, letter, **sent)
        assert (r.status_code, r.json()["error"]) == (422, "needs_model"), sent
        assert r.json()["message"] == ("this document could not be read by position; send it again without "
                                       "model=never to let the model read it")
    # the same in JSON
    r = client.post("/v1/extract", json={"file": base64.b64encode(letter).decode(), "model": "never"}, headers=api_key)
    assert (r.status_code, r.json()["error"]) == (422, "needs_model")
    assert not llm.forbidden()


def test_model_never_on_analyse_fails_the_fields_only(client, api_key, need_engine, no_model):
    out = send(client, api_key, CARD, expect="driver_card", model="never")
    assert out.status_code == 200, out.text
    body = out.json()
    assert body["identify"]["type"] == "driver_card"  # what the paper is, as always
    assert body["extract"] == {"status": "failed", "error": "needs_model", "retryable": False, "message": llm.NEEDS_MODEL}
    sane(body["timings"])
    form = send(client, api_key, CERTIFICATE, expect="vehicle_registration", model="never").json()
    assert form["extract"]["status"] == "done" and form["extract"]["read_by"] == "labels"


def test_model_never_is_checked_before_the_wait_for_the_models_turn(monkeypatch):
    def post(*a, **k):
        raise AssertionError("the model was asked")
    monkeypatch.setattr(llm.httpx, "post", post)
    llm.forbid(True)
    try:
        assert llm._lock.acquire(timeout=1)  # another request has the model: a forbidden call does not wait for it
        try:
            started = time.monotonic()
            llm.answer_by(time.monotonic() + 2)  # a regression waits 2 s and fails, never hangs the suite
            try:
                with pytest.raises(ApiError) as refused:
                    extract._ask("rules", {"type": "object", "properties": {}}, "text")  # every reader asks through here
            finally:
                llm.answer_by(None)
            assert (refused.value.status, refused.value.code) == (422, "needs_model") and time.monotonic() - started < 1
        finally:
            llm._lock.release()
    finally:
        llm.forbid(False)


def test_a_job_takes_model_never_too(need_engine, no_model):
    # a job is read by service.run with the options it was queued with, on the worker's own thread
    options = service.clean_options(None, None, False, "auto", model="never")
    with pytest.raises(ApiError) as refused:
        service.run(synth.image_bytes(LETTER, "JPEG"), options, 2)
    assert refused.value.code == "needs_model" and not llm.forbidden()
    assert service.run(photo(), options, 2)["read_by"] == "labels"
    # a job kept from before the option existed reads as before
    assert service.clean_options(None, None, False, "auto")["model"] == "auto"


def test_a_model_option_that_is_not_known_is_refused(client, api_key, monkeypatch):
    def never(*a, **k):
        raise AssertionError("the file was read")
    monkeypatch.setattr(service, "run", never)
    monkeypatch.setattr(service, "analyse", never)
    picture = synth.image_bytes(LETTER)
    for path in ("/v1/extract", "/v1/analyse", "/v1/ocr", "/v1/jobs"):
        for bad in ("sometimes", "qwen2.5:7b", "no"):
            r = client.post(path, files={"file": ("d.png", picture, "image/png")}, data={"model": bad}, headers=api_key)
            assert (r.status_code, r.json()["error"]) == (422, "bad_request"), (path, bad)
            assert "auto" in r.json()["message"] and "never" in r.json()["message"]
        for bad in (["never"], {"a": 1}, True):
            r = client.post(path, json={"file": base64.b64encode(picture).decode(), "model": bad}, headers=api_key)
            assert (r.status_code, r.json()["error"]) == (422, "bad_request"), (path, bad)
    # a vision reader is a model too
    r = client.post("/v1/extract", files={"file": ("d.png", picture, "image/png")}, data={"model": "never", "engine": "glm"},
                    headers=api_key)
    assert (r.status_code, r.json()["error"]) == (422, "bad_request")
    for good in ("auto", "never", " Never ", ""):
        assert service.clean_options(None, None, False, model=good)["model"] == (good.strip().lower() or "auto")


# --- the warning line of a slow reading ------------------------------------------------------------
def test_a_slow_reading_leaves_one_line_without_any_value(client, api_key, need_engine, no_model, monkeypatch, caplog):
    monkeypatch.setattr(get_settings(), "slow_read_seconds", 0.001)
    with caplog.at_level(logging.WARNING, logger="ocr.service"):
        r = extract_now(client, api_key, photo(), name="lim-ah-kow.jpg", type="mykad", external_ref="ref-SECRET-42")
    assert r.status_code == 200 and r.json()["fields"]["id_number"] == "850412-10-5759"
    slow = [rec.getMessage() for rec in caplog.records if rec.getMessage().startswith("slow read")]
    assert len(slow) == 1, slow
    line = slow[0]
    assert "route=/v1/extract" in line and "type=mykad" in line and "read_as=mykad" in line and "read_by=labels" in line
    assert "model_calls=0" in line and "pages=1" in line and "'picture_ms'" in line and "'total_ms'" in line
    for value in ("850412", "5759", "LIM", "AH KOW", "lim-ah-kow", "ref-SECRET", "JALAN", "AMPANG"):
        assert value not in line, value
    # the other call says the same of itself
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="ocr.service"):
        send(client, api_key, CERTIFICATE, expect="vehicle_registration", external_ref="ref-SECRET-43")
    line = next(rec.getMessage() for rec in caplog.records if rec.getMessage().startswith("slow read"))
    assert "route=/v1/analyse" in line and "type=vehicle_registration" in line and "read_as=vehicle_registration" in line
    for value in ("WXY1234", "AHMAD", "ref-SECRET"):
        assert value not in line, value


def test_a_reading_in_time_or_with_the_line_turned_off_leaves_none(client, api_key, need_engine, no_model, monkeypatch, caplog):
    for limit in (0.0, 600.0):  # 0: off
        monkeypatch.setattr(get_settings(), "slow_read_seconds", limit)
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="ocr.service"):
            assert extract_now(client, api_key, photo(), type="mykad").status_code == 200
        assert not [rec for rec in caplog.records if rec.getMessage().startswith("slow read")]


def test_the_slow_read_setting_is_eight_seconds_unless_set(monkeypatch):
    from app.config import Settings
    assert Settings().slow_read_seconds == 8.0
    monkeypatch.setenv("OCR_SLOW_READ_SECONDS", "2.5")
    assert Settings().slow_read_seconds == 2.5


# --- what the reviewer's mutations showed untested --------------------------------------------------
def test_the_time_turning_lines_into_fields_is_counted(client, api_key, need_engine, no_model, monkeypatch):
    real = extract.run

    def slow_run(*a, **k):
        time.sleep(0.03)
        return real(*a, **k)
    monkeypatch.setattr(extract, "run", slow_run)
    body = extract_now(client, api_key, photo(), type="mykad").json()
    assert body["read_by"] == "labels" and body["timings"]["fields_ms"] >= 30 and body["timings"]["model_ms"] == 0
    sane(body["timings"])


def test_a_type_only_the_model_reads_is_refused_before_the_picture_is_read(client, api_key, no_model, monkeypatch):
    def never(*a, **k):
        raise AssertionError("the picture was read")
    monkeypatch.setattr(service, "recognise", never)
    for kind in ("invoice", "driver_card"):
        r = extract_now(client, api_key, synth.image_bytes(LETTER, "JPEG"), type=kind, model="never")
        assert (r.status_code, r.json()["error"]) == (422, "needs_model"), kind
    assert not llm.forbidden()


def test_the_slow_line_writes_no_kind_a_page_printed(caplog):
    # read_as comes from the page's own words in some readers: only a catalogue name is written out
    result = {"document_type": "LIM AH KOW 850412-10-5759", "read_by": "JALAN AMPANG", "model_calls": 0, "pages": [{}],
              "timings": {"picture_ms": 9000, "fields_ms": 1, "model_ms": 0, "total_ms": 9100}}
    split = {"documents": [{"document_type": "mykad", "read_by": "labels"}, {"document_type": "SECRET CO SDN BHD"}],
             "pages": [{}, {}], "timings": result["timings"]}
    with caplog.at_level(logging.WARNING, logger="ocr.service"):
        service.note_if_slow("/v1/extract", result, "NOT A TYPE 850412")
        service.note_if_slow("/v1/extract", split, ["mykad", "SECRET"])
    lines = [rec.getMessage() for rec in caplog.records if rec.getMessage().startswith("slow read")]
    assert len(lines) == 2
    assert "type=? read_as=? read_by=?" in lines[0]
    assert "type=mykad,? read_as=['mykad', '?'] read_by=['labels', None]" in lines[1]
    for value in ("LIM", "850412", "JALAN", "SECRET", "NOT A TYPE"):
        assert all(value not in line for line in lines), value


def test_a_slow_reading_that_fails_leaves_its_line_too(client, api_key, need_engine, no_model, monkeypatch, caplog):
    monkeypatch.setattr(get_settings(), "slow_read_seconds", 0.001)
    letter = synth.image_bytes(LETTER, "JPEG")
    with caplog.at_level(logging.WARNING, logger="ocr.service"):
        r = extract_now(client, api_key, letter, name="lim-ah-kow.jpg", model="never", external_ref="ref-SECRET-44")
    assert (r.status_code, r.json()["error"]) == (422, "needs_model")
    lines = [rec.getMessage() for rec in caplog.records if rec.getMessage().startswith("slow read")]
    assert len(lines) == 1, lines
    line = lines[0]
    assert "route=/v1/extract" in line and "type=auto" in line and "error=needs_model" in line and "status=422" in line
    assert "'picture_ms'" in line and "'model_ms': 0" in line and "'total_ms'" in line
    assert "lim-ah-kow" not in line and "ref-SECRET" not in line and "position" not in line  # nor the message
    # analyse: the fields failed, the call did not; its line says so
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="ocr.service"):
        assert send(client, api_key, CARD, expect="driver_card", model="never").status_code == 200
    line = next(rec.getMessage() for rec in caplog.records if rec.getMessage().startswith("slow read"))
    assert "route=/v1/analyse" in line and "type=driver_card" in line and line.endswith(" error=needs_model")


def test_a_model_that_times_out_leaves_the_slow_line(client, api_key, need_engine, monkeypatch, caplog):
    monkeypatch.setattr(get_settings(), "slow_read_seconds", 0.001)
    monkeypatch.setattr(llm, "ready", lambda *a, **k: True)

    def post(*a, **k):
        time.sleep(0.02)
        raise llm.httpx.ReadTimeout("slow")
    monkeypatch.setattr(llm.httpx, "post", post)
    with caplog.at_level(logging.WARNING, logger="ocr.service"):
        r = extract_now(client, api_key, synth.image_bytes(LETTER, "JPEG"), type="invoice")
    assert r.status_code >= 500, r.text
    line = next(rec.getMessage() for rec in caplog.records if rec.getMessage().startswith("slow read"))
    assert "type=invoice" in line and f"error={r.json()['error']}" in line and f"status={r.status_code}" in line
    assert "'model_ms'" in line
