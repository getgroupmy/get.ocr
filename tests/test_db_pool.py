"""A request gives its database connection back while it reads its file. Held for the whole
request, a burst of uploads (a ride app sending the four photos of many vehicles at once) used
every connection of the pool while the readings queued, and the next request waited 30 s for one
and failed with a 500."""
import base64
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import TimeoutError as SATimeoutError
from sqlalchemy.orm import sessionmaker

from app import auth, db as dbmod, service
from app.config import get_settings

PNG = base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6300010000050001a5f645400000000049454e44ae426082")).decode()


def _answer(pages=1):
    return {"pages": [{"page": 1, "text": ""}] * pages, "text": "", "duration_ms": 1, "document_type": None}


@pytest.fixture
def small_pool(monkeypatch):
    """Two connections and no overflow, given up on after 2 s: a burst of three finds it out."""
    url = get_settings().db_url
    small = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30} if url.startswith("sqlite") else {},
                          pool_size=2, max_overflow=0, pool_timeout=2)
    monkeypatch.setattr(dbmod, "_Session", sessionmaker(small, expire_on_commit=False))
    yield small
    small.dispose()


def test_no_connection_is_held_while_the_file_is_read(client, api_key, small_pool, monkeypatch):
    seen = []

    def run(data, options, max_pages):  # noqa: ANN001, ANN202
        samples = []
        for _ in range(5):  # the fewest checked out over a moment: a background thread may take one briefly
            samples.append(small_pool.pool.checkedout())
            time.sleep(0.01)
        seen.append(min(samples))
        return _answer()
    monkeypatch.setattr(service, "run", run)
    for path in ("/v1/ocr", "/v1/extract"):
        r = client.post(path, json={"file": PNG, "type": "custom", "fields": "plate_number"} if path == "/v1/extract"
                        else {"file": PNG}, headers=api_key)
        assert r.status_code == 200, r.text
    assert seen == [0, 0]


def test_a_burst_of_slow_readings_never_runs_out_of_connections(client, api_key, small_pool, monkeypatch):
    def run(data, options, max_pages):  # noqa: ANN001, ANN202
        time.sleep(2.5)  # longer than the 2 s a request may wait for a connection
        return _answer()
    monkeypatch.setattr(service, "run", run)
    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(lambda _: client.post("/v1/extract", json={"file": PNG, "type": "custom",
                                                                         "fields": "plate_number"},
                                                    headers=api_key).status_code, range(4)))
    # four readings at once on a pool of two: with each holding its connection while it read, the third
    # and the fourth waited for one longer than they may and failed
    assert codes == [200] * 4


def _take_the_pool(engine, seconds):  # noqa: ANN001, ANN202
    """Every connection of the pool, held by others for `seconds`: the pool is dry when the reading ends."""
    held = [engine.connect() for _ in range(engine.pool.size())]

    def give_back():  # noqa: ANN202
        for c in held:
            c.close()
    threading.Timer(seconds, give_back).start()


def _usage_rows(kind):  # noqa: ANN001, ANN202
    from sqlalchemy import func, select
    from app.db import Usage, session_scope
    with session_scope() as db:
        return db.scalar(select(func.count()).select_from(Usage).where(Usage.kind == kind)) or 0


@pytest.mark.parametrize("path", ["/v1/ocr", "/v1/extract", "/v1/analyse"])
def test_a_reading_is_answered_when_the_pool_is_dry_after_it(client, api_key, small_pool, monkeypatch, path):
    def run(data, options, max_pages):  # noqa: ANN001, ANN202
        _take_the_pool(small_pool, 3)
        return _answer()

    def analyse(data, options, asked, max_pages):  # noqa: ANN001, ANN202
        _take_the_pool(small_pool, 3)
        return {"want": ["identify"], "identify": {"type": None}, "pages": 1, "pages_read": 1, "duration_ms": 1}
    monkeypatch.setattr(service, "run", run)
    monkeypatch.setattr(service, "analyse", analyse)
    body = {"file": PNG, "type": "custom", "fields": "plate_number"} if path == "/v1/extract" else {"file": PNG}
    r = client.post(path, json=body, headers=api_key)
    # the lines of the call are lost (a warning says so); the reading is not
    assert r.status_code == 200, r.text
    time.sleep(1.2)  # the connections come back before the next test


def test_a_failed_reading_keeps_its_own_error_when_the_pool_is_dry(client, api_key, small_pool, monkeypatch):
    from app.errors import ApiError

    def run(data, options, max_pages):  # noqa: ANN001, ANN202
        _take_the_pool(small_pool, 3)
        raise ApiError(422, "no_text", "no text was found in the document")
    monkeypatch.setattr(service, "run", run)
    r = client.post("/v1/ocr", json={"file": PNG}, headers=api_key)
    assert (r.status_code, r.json()["error"]) == (422, "no_text")  # never "busy": sending it again cannot help
    time.sleep(1.2)


def test_searchable_writes_its_usage_line_before_it_answers(client, api_key, small_pool, monkeypatch):
    from app import searchable
    before = _usage_rows("sync")
    monkeypatch.setattr(searchable, "build", lambda *a, **k: (b"%PDF-1.4 made up", 1))
    r = client.post("/v1/searchable", json={"file": PNG}, headers=api_key)
    assert r.status_code == 200
    assert _usage_rows("sync") == before + 1
    # and with the pool dry after it, the PDF is still answered (the line alone is lost)

    def build(*a, **k):  # noqa: ANN002, ANN003, ANN202
        _take_the_pool(small_pool, 3)
        return b"%PDF-1.4 made up", 1
    monkeypatch.setattr(searchable, "build", build)
    r = client.post("/v1/searchable", json={"file": PNG}, headers=api_key)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    time.sleep(1.2)


def test_a_pool_that_runs_dry_answers_busy_not_a_server_error(client, api_key, monkeypatch):
    def dry(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise SATimeoutError("QueuePool limit reached")
    monkeypatch.setattr(auth, "find_client", dry)
    r = client.post("/v1/ocr", json={"file": PNG}, headers=api_key)
    assert r.status_code == 503
    assert r.json()["error"] == "busy"
    assert r.headers["retry-after"] == "5"


def test_a_dry_pool_gives_the_memory_keys_as_unknown_not_missing(client, api_key, small_pool, monkeypatch):
    def run(data, options, max_pages):  # noqa: ANN001, ANN202
        _take_the_pool(small_pool, 3)
        return {**_answer(), "document_type": "custom", "fields": {"plate_number": "ABC1234"}}
    monkeypatch.setattr(service, "run", run)
    r = client.post("/v1/extract", json={"file": PNG, "type": "custom", "fields": "plate_number"}, headers=api_key)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["duplicate_file_first_seen"] is None
    assert body["corrected_from_memory"] == {}
    assert body["duplicate"] == {"same_document_first_seen": None}
    time.sleep(1.2)


def test_a_job_waits_for_a_connection_rather_than_being_left_half_done(monkeypatch):
    tries = []

    def write():  # noqa: ANN202
        tries.append(1)
        if len(tries) < 3:
            raise SATimeoutError("QueuePool limit reached")
        return "written"
    monkeypatch.setattr(service.time, "sleep", lambda s: None)
    assert service._when_free(write) == "written" and len(tries) == 3


def test_no_copy_is_written_when_no_connection_comes_free(small_pool):
    from app import copies
    folder = get_settings().audit_dir
    before = set(folder.iterdir()) if folder.is_dir() else set()
    _take_the_pool(small_pool, 3)
    with dbmod.session_scope() as db:
        copies.keep(db, "document", ["doc_made_up"], "no-client", b"\xff\xd8\xff made-up picture bytes")  # never raises
    after = set(folder.iterdir()) if folder.is_dir() else set()
    assert after == before
    time.sleep(1.2)


@pytest.mark.parametrize("fails", [False, True])
def test_the_console_update_keeps_its_outcome_when_the_log_line_cannot_be_written(client, monkeypatch, fails):
    from app import system
    from app.routers import admin
    from tests.conftest import ADMIN
    restarts = []

    def update():  # noqa: ANN202
        if fails:
            raise system.UpdateError("the new version did not start; rolled back")
        return {"from": "aaaa", "to": "bbbb", "applied": [], "steps": []}

    def no_line(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise SATimeoutError("QueuePool limit reached")
    monkeypatch.setattr(system, "update", update)
    monkeypatch.setattr(system, "record", lambda entry: None)
    monkeypatch.setattr(system, "restart_soon", lambda: restarts.append(1))
    monkeypatch.setattr(admin, "_may_update", lambda request: "owner")
    monkeypatch.setattr(admin, "_audit", no_line)
    r = client.post("/admin/api/system/update", headers=ADMIN)
    if fails:
        assert (r.status_code, r.json()["error"]) == (409, "update_failed") and not restarts
    else:
        assert r.status_code == 200 and restarts == [1]
