"""Copies of uploaded files kept for the owner to look at, 7 days at most, then destroyed. Made-up
pictures and documents only."""
import hashlib
import io
import os
import pathlib
import shutil
import sqlite3
import subprocess
import tarfile
import time
from datetime import timedelta

import pytest
from PIL import Image
from sqlalchemy import select

from app import copies, service
from app.config import get_settings
from app.db import Audit, AuditCopy, AuthenticityCheck, DocumentRecord, session_scope, utcnow
from tests import synth
from tests.conftest import ADMIN

ROOT = pathlib.Path(__file__).resolve().parent.parent
LINES = ["MADE UP NOTE 7781", "Nothing real here"]


def picture(seed: int, fmt: str = "PNG") -> bytes:
    """A small made-up picture, different for every seed."""
    img = Image.new("RGB", (160, 120), (200, 210, 220))
    img.putpixel((seed % 160, (seed // 160) % 120), (seed % 255, 3, 7))
    out = io.BytesIO()
    img.save(out, fmt)
    return out.getvalue()


def rows_for(record_id: str) -> list:
    with session_scope() as db:
        return db.scalars(select(AuditCopy).where(AuditCopy.record_id == record_id)).all()


def line_of(client, key, ref: str) -> str:
    docs = client.get(f"/v1/documents?external_ref={ref}", headers=key).json()["documents"]
    assert len(docs) == 1, docs
    return docs[0]["id"]


def file_of(sha: str) -> pathlib.Path:
    return get_settings().audit_dir / f"{sha}.bin"


def ocr(client, key, data: bytes, ref: str, name: str = "a.png"):
    r = client.post("/v1/ocr", files={"file": (name, data, "application/octet-stream")}, data={"external_ref": ref,
                                                                                                "detail": "text"}, headers=key)
    assert r.status_code == 200, r.text
    return line_of(client, key, ref)


def user(client, role: str) -> dict:
    made = client.post("/admin/api/users", json={"name": f"Made-up {role}", "role": role}, headers=ADMIN)
    assert made.status_code == 201, made.text
    return {"X-Admin-Token": made.json()["token"]}


@pytest.fixture()
def fast_reading(monkeypatch):
    """The readings stand in for the engine: the copy is what is tested, not the reading."""
    def run(data, options, max_pages):  # noqa: ANN001, ANN202
        return {"kind": "image", "page_count": 1, "pages": [{"page": 1, "text": "", "lines": []}], "text": "",
                "duration_ms": 1, "document_type": None, "document_label": None}
    monkeypatch.setattr(service, "run", run)


# --- what is kept ------------------------------------------------------------------------------
def test_the_settings_never_keep_a_copy_more_than_7_days(monkeypatch):
    s = get_settings()
    assert s.audit_copy_days == 7 and s.audit_copy_max_gb == 5 and copies.keep_days() == 7
    monkeypatch.setattr(s, "audit_copy_days", 30)
    assert copies.keep_days() == 7
    monkeypatch.setattr(s, "audit_copy_days", -1)
    assert copies.keep_days() == 0
    monkeypatch.setenv("OCR_AUDIT_COPY_DAYS", "90")
    from app.config import Settings
    assert Settings().audit_copy_keep_days == 7


def test_the_kind_is_known_by_the_first_bytes_never_the_name():
    assert copies.sniff(picture(1, "JPEG")) == "image/jpeg"
    assert copies.sniff(picture(1, "PNG")) == "image/png"
    assert copies.sniff(picture(1, "WEBP")) == "image/webp"
    assert copies.sniff(b"%PDF-1.7\n...") == "application/pdf"
    assert copies.sniff(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00") == "image/heic"
    assert copies.sniff(b"\x00\x00\x00\x18ftypavif\x00\x00\x00\x00") == "application/octet-stream"
    assert copies.sniff(b"<svg xmlns='http://www.w3.org/2000/svg'/>") == "application/octet-stream"


def test_a_plain_reading_keeps_the_file_exactly_encrypted_and_for_7_days(client, api_key, need_engine):
    data = synth.image_bytes(LINES)
    rid = ocr(client, api_key, data, "copy-ocr-1")
    [row] = rows_for(rid)
    sha = hashlib.sha256(data).hexdigest()
    assert (row.record_kind, row.sha256, row.size_bytes, row.content_type) == ("document", sha, len(data), "image/png")
    assert row.expires_at - row.at == timedelta(days=7)
    stored = file_of(sha).read_bytes()
    assert data not in stored and b"PNG" not in stored[:64]  # encrypted
    assert copies.load(row) == data  # and exactly what was received


def test_extract_analyse_jobs_and_authenticity_keep_a_copy(client, api_key, fast_reading):
    one, two, three, four = (picture(n) for n in (11, 12, 13, 14))
    r = client.post("/v1/extract", files={"file": ("e.png", one, "image/png")}, data={"external_ref": "copy-ex-1"},
                    headers=api_key)
    assert r.status_code == 200, r.text
    assert [x.sha256 for x in rows_for(line_of(client, api_key, "copy-ex-1"))] == [hashlib.sha256(one).hexdigest()]

    def analyse(data, options, asked, max_pages):  # noqa: ANN001, ANN202
        return {"identify": {"type": None}, "pages": [{"page": 1}], "pages_read": 1, "duration_ms": 1, "extract": None}
    service_analyse = service.analyse
    service.analyse = analyse
    try:
        r = client.post("/v1/analyse", files={"file": ("a.png", two, "image/png")},
                        data={"external_ref": "copy-an-1", "want": "identify"}, headers=api_key)
    finally:
        service.analyse = service_analyse
    assert r.status_code == 200, r.text
    assert [x.sha256 for x in rows_for(line_of(client, api_key, "copy-an-1"))] == [hashlib.sha256(two).hexdigest()]

    r = client.post("/v1/jobs", files={"file": ("j.png", three, "image/png")}, data={"external_ref": "copy-job-1"},
                    headers=api_key)
    jid = r.json()["id"]
    end = time.time() + 30
    while client.get(f"/v1/jobs/{jid}", headers=api_key).json()["status"] not in ("completed", "failed"):
        assert time.time() < end
        time.sleep(0.05)
    assert [x.sha256 for x in rows_for(line_of(client, api_key, "copy-job-1"))] == [hashlib.sha256(three).hexdigest()]

    r = client.post("/v1/authenticity/check", files={"file": ("p.png", four, "image/png")}, headers=api_key)
    assert r.status_code == 200, r.text
    [row] = rows_for(r.json()["check_id"])
    assert row.record_kind == "authenticity" and row.sha256 == r.json()["input_sha256"]


def test_other_calls_keep_nothing(client, api_key, need_engine):
    with session_scope() as db:
        before = db.scalar(select(AuditCopy.id).order_by(AuditCopy.id.desc()).limit(1))
    r = client.post("/v1/searchable", files={"file": ("s.png", picture(21), "image/png")}, headers=api_key)
    assert r.status_code == 200, r.text
    with session_scope() as db:
        assert db.scalar(select(AuditCopy.id).order_by(AuditCopy.id.desc()).limit(1)) == before


def test_the_same_bytes_twice_are_one_file_and_two_lines(client, api_key, fast_reading):
    data = picture(31)
    a, b = ocr(client, api_key, data, "copy-twice-1"), ocr(client, api_key, data, "copy-twice-2")
    sha = hashlib.sha256(data).hexdigest()
    with session_scope() as db:
        assert sorted(db.scalars(select(AuditCopy.record_id).where(AuditCopy.sha256 == sha))) == sorted([a, b])
    assert len([p for p in get_settings().audit_dir.iterdir() if p.name.startswith(sha)]) == 1
    assert client.delete(f"/v1/documents/{a}", headers=api_key).status_code == 204
    assert rows_for(a) == [] and file_of(sha).exists()  # still the other line's
    assert client.delete(f"/v1/documents/{b}", headers=api_key).status_code == 204
    assert rows_for(b) == [] and not file_of(sha).exists()


def test_deleting_a_job_deletes_its_copy(client, api_key, fast_reading):
    data = picture(41)
    jid = client.post("/v1/jobs", files={"file": ("j.png", data, "image/png")}, data={"external_ref": "copy-job-2"},
                      headers=api_key).json()["id"]
    end = time.time() + 30
    while client.get(f"/v1/jobs/{jid}", headers=api_key).json()["status"] not in ("completed", "failed"):
        assert time.time() < end
        time.sleep(0.05)
    rid = line_of(client, api_key, "copy-job-2")
    assert rows_for(rid) and file_of(hashlib.sha256(data).hexdigest()).exists()
    assert client.delete(f"/v1/jobs/{jid}", headers=api_key).status_code == 204
    assert rows_for(rid) == [] and not file_of(hashlib.sha256(data).hexdigest()).exists()


def test_a_line_purged_by_record_days_loses_its_copy(client, api_key, fast_reading, monkeypatch):
    data = picture(51)
    rid = ocr(client, api_key, data, "copy-purge-1")
    with session_scope() as db:
        db.scalar(select(DocumentRecord).where(DocumentRecord.public_id == rid)).at = utcnow() - timedelta(days=40)
    monkeypatch.setattr(get_settings(), "record_days", 30)
    service.housekeeping()
    assert rows_for(rid) == [] and not file_of(hashlib.sha256(data).hexdigest()).exists()



def test_an_authenticity_check_purged_by_record_days_loses_its_copy(client, api_key, fast_reading, monkeypatch):
    data = picture(52)
    r = client.post("/v1/authenticity/check", files={"file": ("p.png", data, "image/png")}, headers=api_key)
    assert r.status_code == 200, r.text
    cid = r.json()["check_id"]
    assert rows_for(cid) and file_of(hashlib.sha256(data).hexdigest()).exists()
    with session_scope() as db:
        db.scalar(select(AuthenticityCheck).where(AuthenticityCheck.check_id == cid)).at = utcnow() - timedelta(days=40)
    monkeypatch.setattr(get_settings(), "record_days", 30)
    service.housekeeping()
    assert rows_for(cid) == [] and not file_of(hashlib.sha256(data).hexdigest()).exists()


def test_a_locked_pdf_is_kept_opened_without_its_password(client, api_key, fast_reading):
    locked = (ROOT / "tests" / "pictures" / "locked.pdf").read_bytes()
    r = client.post("/v1/ocr", files={"file": ("l.pdf", locked, "application/pdf")},
                    data={"external_ref": "copy-locked-1", "pdf_password": "rahsia123"}, headers=api_key)
    assert r.status_code == 200, r.text
    [row] = rows_for(line_of(client, api_key, "copy-locked-1"))
    kept = copies.load(row)
    assert row.sha256 == hashlib.sha256(kept).hexdigest() != hashlib.sha256(locked).hexdigest()
    assert row.content_type == "application/pdf" and b"rahsia123" not in kept
    from app import documents
    assert documents.unlock(kept, "made-up") == kept  # opens with no password: the owner can look at it

# --- destruction -------------------------------------------------------------------------------
def test_a_copy_goes_at_its_time_and_after_7_days_whatever_the_setting(client, api_key, fast_reading, monkeypatch):
    first, second = picture(61), picture(62)
    a, b = ocr(client, api_key, first, "copy-exp-1"), ocr(client, api_key, second, "copy-exp-2")
    with session_scope() as db:
        db.scalar(select(AuditCopy).where(AuditCopy.record_id == a)).expires_at = utcnow() - timedelta(seconds=1)
    service.housekeeping()
    assert rows_for(a) == [] and not file_of(hashlib.sha256(first).hexdigest()).exists()
    assert rows_for(b)

    monkeypatch.setattr(get_settings(), "audit_copy_days", 30)  # taken as 7
    with session_scope() as db:
        row = db.scalar(select(AuditCopy).where(AuditCopy.record_id == b))
        row.at, row.expires_at = utcnow() - timedelta(days=7, minutes=1), utcnow() + timedelta(days=20)
    service.housekeeping()
    assert rows_for(b) == [] and not file_of(hashlib.sha256(second).hexdigest()).exists()
    assert client.get(f"/v1/documents?external_ref=copy-exp-2", headers=api_key).json()["documents"]  # the line stays



@pytest.mark.parametrize("ahead", [timedelta(days=2), timedelta(days=365)])
def test_a_copy_written_while_the_clock_was_ahead_is_destroyed(client, api_key, fast_reading, ahead):
    data = picture(63 + ahead.days)
    rid = ocr(client, api_key, data, f"copy-ahead-{ahead.days}")
    path = file_of(hashlib.sha256(data).hexdigest())
    with session_scope() as db:
        row = db.scalar(select(AuditCopy).where(AuditCopy.record_id == rid))
        row.at = utcnow() + ahead
        row.expires_at = row.at + timedelta(days=7)
    later = time.time() + ahead.total_seconds()
    os.utime(path, (later, later))
    stray = get_settings().audit_dir / (("c" if ahead.days < 30 else "d") * 64 + ".bin")
    stray.write_bytes(b"made-up")
    os.utime(stray, (later, later))  # no row refers to it, and it is dated ahead: not a file just written
    line = next(d for d in client.get("/admin/api/documents", headers=ADMIN).json()["documents"] if d["id"] == rid)
    assert line["copy"] is None  # not shown, even before the housekeeping
    assert client.get(f"/admin/documents/{rid}/copy", headers=ADMIN).status_code == 404
    service.housekeeping()
    assert rows_for(rid) == [] and not path.exists() and not stray.exists()


def test_a_row_dated_ahead_goes_even_when_its_file_is_not(client, api_key, fast_reading):
    data = picture(64)
    rid = ocr(client, api_key, data, "copy-ahead-row")
    with session_scope() as db:
        row = db.scalar(select(AuditCopy).where(AuditCopy.record_id == rid))
        row.expires_at = utcnow() + timedelta(days=30)  # beyond 7 days from now, whatever `at` says
    assert client.get(f"/admin/documents/{rid}/copy", headers=ADMIN).status_code == 404
    service.housekeeping()
    assert rows_for(rid) == [] and not file_of(hashlib.sha256(data).hexdigest()).exists()

def test_a_larger_setting_still_writes_7_days(client, api_key, fast_reading, monkeypatch):
    monkeypatch.setattr(get_settings(), "audit_copy_days", 365)
    [row] = rows_for(ocr(client, api_key, picture(71), "copy-365"))
    assert row.expires_at - row.at == timedelta(days=7)


def test_setting_0_keeps_nothing_and_destroys_all(client, api_key, fast_reading, monkeypatch):
    kept = ocr(client, api_key, picture(81), "copy-zero-1")
    assert rows_for(kept)
    monkeypatch.setattr(get_settings(), "audit_copy_days", 0)
    none = ocr(client, api_key, picture(82), "copy-zero-2")
    assert rows_for(none) == []
    stray = get_settings().audit_dir / ("0" * 64 + ".bin")
    stray.write_bytes(b"made-up")  # a file no row refers to, just written
    service.housekeeping()
    with session_scope() as db:
        assert db.scalar(select(AuditCopy.id).limit(1)) is None
    assert [p for p in get_settings().audit_dir.iterdir() if p.is_file()] == []


def test_stray_and_old_files_are_destroyed(client, api_key, fast_reading):
    folder = get_settings().audit_dir
    folder.mkdir(parents=True, exist_ok=True)
    fresh, old = folder / ("a" * 64 + ".bin"), folder / ("b" * 64 + ".bin")
    fresh.write_bytes(b"x")
    old.write_bytes(b"y")
    past = time.time() - 3600
    os.utime(old, (past, past))
    data = picture(91)
    rid = ocr(client, api_key, data, "copy-stray-1")
    long_ago = time.time() - 8 * 86400
    os.utime(file_of(hashlib.sha256(data).hexdigest()), (long_ago, long_ago))  # older than 7 days by its time
    service.housekeeping()
    assert fresh.exists()  # a copy whose line is still being written is left alone for a while
    assert not old.exists()
    assert not file_of(hashlib.sha256(data).hexdigest()).exists() and rows_for(rid) == []
    fresh.unlink()


def test_over_the_size_cap_the_oldest_go_first(monkeypatch):
    datas = [picture(100 + n) for n in range(3)]
    size = max(len(d) for d in datas)
    with session_scope() as db:
        held = copies._total_bytes(db)  # what the other tests left
    monkeypatch.setattr(get_settings(), "audit_copy_max_gb", (held + 2.5 * size) / 1024 ** 3)
    with session_scope() as db:
        for n, d in enumerate(datas):
            copies.keep(db, "document", [f"doc_cap{n}"], "cli_madeup", d)
            db.flush()  # older than anything the other tests left, oldest first
            db.execute(AuditCopy.__table__.update().where(AuditCopy.record_id == f"doc_cap{n}")
                       .values(at=utcnow() - timedelta(days=6, minutes=10 - n)))
    assert rows_for("doc_cap0") == [] and not file_of(hashlib.sha256(datas[0]).hexdigest()).exists()
    assert rows_for("doc_cap1") and rows_for("doc_cap2")
    with session_scope() as db:
        copies.forget(db, "document", ["doc_cap1", "doc_cap2"])


def test_a_failing_copy_never_fails_the_call(client, api_key, fast_reading, monkeypatch, caplog):
    def broken(sha):  # noqa: ANN001, ANN202
        raise OSError("disk full")
    monkeypatch.setattr(copies, "_path", broken)
    r = client.post("/v1/ocr", files={"file": ("a.png", picture(111), "image/png")}, data={"external_ref": "copy-fail-1"},
                    headers=api_key)
    assert r.status_code == 200
    monkeypatch.undo()
    rid = line_of(client, api_key, "copy-fail-1")  # the line is written all the same
    assert rows_for(rid) == []
    assert "audit copy could not be kept" in caplog.text and "disk full" not in caplog.text


# --- looking at them ---------------------------------------------------------------------------
def test_who_may_see_a_copy_and_how_it_is_sent(client, api_key, fast_reading):
    data = picture(121, "JPEG")
    rid = ocr(client, api_key, data, "copy-view-1", name="v.jpg")
    viewer, admin = user(client, "viewer"), user(client, "admin")
    assert client.get(f"/admin/documents/{rid}/copy").status_code == 401
    assert client.get(f"/admin/documents/{rid}/copy", headers=api_key).status_code == 401  # never an API client
    r = client.get(f"/admin/documents/{rid}/copy", headers=viewer)
    assert r.status_code == 403
    assert client.delete(f"/admin/documents/{rid}/copy", headers=viewer).status_code == 403
    for who in (admin, ADMIN):
        r = client.get(f"/admin/documents/{rid}/copy", headers=who)
        assert r.status_code == 200 and r.content == data
        assert r.headers["content-type"] == "image/jpeg"
        assert r.headers["cache-control"] == "no-store"
        assert r.headers["content-disposition"].startswith("inline")
        assert r.headers["x-content-type-options"] == "nosniff"
        csp = r.headers["content-security-policy"]
        assert "default-src 'none'" in csp and "script-src" not in csp and "sandbox" in csp
    listed = client.get("/admin/api/documents", headers=ADMIN).json()
    line = next(d for d in listed["documents"] if d["id"] == rid)
    assert line["copy"] == "kept" and line["copy_until"].endswith("Z") and listed["may_view_copies"] is True
    assert client.get("/admin/api/documents", headers=viewer).json()["may_view_copies"] is False
    events = client.get("/admin/api/audit", headers=ADMIN).json()["events"]
    seen = [e for e in events if e["action"] == "copy.viewed" and rid in (e["target"] or "")]
    assert len(seen) == 2 and any("(by owner)" in e["target"] for e in seen)
    assert all(str(data) not in str(e) for e in events)
    assert client.get("/v1/documents/" + rid + "/copy", headers=api_key).status_code in (404, 405)

    assert client.delete(f"/admin/documents/{rid}/copy", headers=admin).status_code == 204
    assert client.get(f"/admin/documents/{rid}/copy", headers=ADMIN).status_code == 404
    assert any(e["action"] == "copy.destroyed" and rid in e["target"]
               for e in client.get("/admin/api/audit", headers=ADMIN).json()["events"])
    line = next(d for d in client.get("/admin/api/documents", headers=ADMIN).json()["documents"] if d["id"] == rid)
    assert line["copy"] is None and line["copy_until"] is None


@pytest.mark.parametrize("body", [b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
                                  b"<!doctype html><html><script>alert(1)</script></html>"])
def test_svg_or_html_is_only_ever_a_download(client, api_key, fast_reading, body):
    rid = ocr(client, api_key, body, "copy-svg-" + hashlib.sha256(body).hexdigest()[:8], name="x.svg")
    r = client.get(f"/admin/documents/{rid}/copy", headers=ADMIN)
    assert r.status_code == 200 and r.content == body
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith("attachment")
    assert r.headers["x-content-type-options"] == "nosniff" and "sandbox" in r.headers["content-security-policy"]


def test_a_pdf_is_shown_inline(client, api_key, fast_reading):
    pdf = synth.text_pdf("MADE UP LETTER 42")
    rid = ocr(client, api_key, pdf, "copy-pdf-1", name="l.pdf")
    r = client.get(f"/admin/documents/{rid}/copy", headers=ADMIN)
    assert r.status_code == 200 and r.content == pdf and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("inline") and "script-src" not in r.headers["content-security-policy"]


def test_a_heic_copy_is_shown_as_a_jpeg_and_kept_as_it_came(client, api_key, fast_reading):
    pillow_heif = pytest.importorskip("pillow_heif")
    out = io.BytesIO()
    try:
        pillow_heif.from_pillow(Image.new("RGB", (64, 48), (120, 30, 200))).save(out, quality=80)
    except Exception as exc:  # noqa: BLE001 - a build without a HEIC encoder
        pytest.skip(f"no HEIC encoder here: {exc}")
    heic = out.getvalue()
    assert copies.sniff(heic) == "image/heic"
    rid = ocr(client, api_key, heic, "copy-heic-1", name="p.heic")
    [row] = rows_for(rid)
    assert row.content_type == "image/heic" and copies.load(row) == heic
    r = client.get(f"/admin/documents/{rid}/copy", headers=ADMIN)
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:3] == b"\xff\xd8\xff"
    assert Image.open(io.BytesIO(r.content)).size == (64, 48)
    assert copies.load(rows_for(rid)[0]) == heic


def test_a_restored_row_without_its_file_shows_copy_gone(client, api_key, fast_reading):
    data = picture(131)
    rid = ocr(client, api_key, data, "copy-gone-1")
    file_of(hashlib.sha256(data).hexdigest()).unlink()  # as after a restore: files are never in a backup
    line = next(d for d in client.get("/admin/api/documents", headers=ADMIN).json()["documents"] if d["id"] == rid)
    assert line["copy"] == "gone" and line["copy_until"] is None
    assert client.get(f"/admin/documents/{rid}/copy", headers=ADMIN).status_code == 410
    service.housekeeping()  # the row goes at its time; nothing breaks meanwhile


def test_the_authenticity_list_and_its_copies(client, api_key):
    data = picture(141, "JPEG")
    r = client.post("/v1/authenticity/check", files={"file": ("p.jpg", data, "image/jpeg")},
                    data={"document_type": "driving_licence", "side": "front"}, headers=api_key)
    assert r.status_code == 200, r.text
    cid = r.json()["check_id"]
    listed = client.get("/admin/api/authenticity", headers=ADMIN).json()
    line = next(c for c in listed["checks"] if c["id"] == cid)
    assert (line["document_type"], line["side"], line["status"]) == ("driving_licence", "front", r.json()["status"])
    assert line["copy"] == "kept" and isinstance(line["reasons"], list) and line["client"]
    assert listed["checks"][0]["at"] >= listed["checks"][-1]["at"]  # newest first
    viewer = user(client, "viewer")
    assert client.get("/admin/api/authenticity", headers=viewer).status_code == 200
    assert client.get(f"/admin/authenticity/{cid}/copy", headers=viewer).status_code == 403
    got = client.get(f"/admin/authenticity/{cid}/copy", headers=ADMIN)
    assert got.status_code == 200 and got.content == data
    assert hashlib.sha256(got.content).hexdigest() == r.json()["input_sha256"]
    assert any(e["action"] == "copy.viewed" and cid in e["target"]
               for e in client.get("/admin/api/audit", headers=ADMIN).json()["events"])
    with session_scope() as db:
        assert all(data not in (a.target or "").encode() for a in db.scalars(select(Audit)))


def test_the_console_counts_the_copies_without_names(client):
    s = client.get("/admin/api/stats", headers=ADMIN).json()["audit_copies"]
    assert set(s) == {"files", "bytes", "keep_days"} and s["keep_days"] == 7


def test_the_console_page_says_how_long_copies_are_kept():
    page = (ROOT / "app" / "static" / "admin.html").read_text()
    assert "Copies of files are kept" in page and "never in a backup" in page and "Authenticity checks" in page


# --- backups -----------------------------------------------------------------------------------
def test_the_backup_never_holds_the_audit_folder(tmp_path):
    script = (ROOT / "scripts" / "backup.sh").read_text()
    assert 'rm -rf "$TMP/data/audit"' in script
    assert 'cp -R "$DATA" ' not in script and 'cp -R "$DATA"/' not in script  # never the whole data folder
    home = tmp_path / "checkout"
    (home / "scripts").mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "backup.sh", home / "scripts" / "backup.sh")
    data = tmp_path / "data"
    (data / "inputs").mkdir(parents=True)
    (data / "audit").mkdir()
    (data / "inputs" / "job_madeup.bin").write_bytes(b"queued")
    (data / "audit" / ("c" * 64 + ".bin")).write_bytes(b"made-up copy")
    sqlite3.connect(str(data / "ocr.db")).execute("create table t (x)").connection.commit()
    (home / ".env").write_text(f"OCR_DATA_DIR={data}\n")
    out = subprocess.run(["bash", str(home / "scripts" / "backup.sh"), str(tmp_path / "backups")], capture_output=True,
                         text=True, timeout=60)
    assert out.returncode == 0, out.stderr + out.stdout
    [archive] = list((tmp_path / "backups").glob("get-ocr-*.tar.gz"))
    names = tarfile.open(archive).getnames()
    assert "data/ocr.db" in names and "data/inputs/job_madeup.bin" in names
    assert not [n for n in names if "audit" in n]
