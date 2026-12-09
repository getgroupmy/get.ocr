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
    gate = threading.Lock()  # the readings take turns, as the engine and the model do

    def run(data, options, max_pages):  # noqa: ANN001, ANN202
        with gate:
            time.sleep(0.5)
        return _answer()
    monkeypatch.setattr(service, "run", run)
    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = list(pool.map(lambda _: client.post("/v1/extract", json={"file": PNG, "type": "custom",
                                                                         "fields": "plate_number"},
                                                    headers=api_key).status_code, range(6)))
    # six readings of 0.5 s in turn take 3 s, longer than the 2 s a request may wait for a connection
    assert codes == [200] * 6


def test_a_pool_that_runs_dry_answers_busy_not_a_server_error(client, api_key, monkeypatch):
    def dry(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise SATimeoutError("QueuePool limit reached")
    monkeypatch.setattr(auth, "find_client", dry)
    r = client.post("/v1/ocr", json={"file": PNG}, headers=api_key)
    assert r.status_code == 503
    assert r.json()["error"] == "busy"
    assert r.headers["retry-after"] == "5"
