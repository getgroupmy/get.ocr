"""Copies of uploaded files kept for the owner to look at in the console, for 7 days at most, then
destroyed. One encrypted file per distinct content at data_dir/audit/<sha256>.bin (the AAD is the
sha256), and one row in `audit_copies` for every line of the record of documents read (or every
authenticity check) that refers to it. A file goes when no row refers to it any more.

Keeping a copy never fails or holds up the call it belongs to: anything that goes wrong is logged
(without content) and given up. The copies are never part of a backup (scripts/backup.sh)."""
from __future__ import annotations
from typing import Iterable, Optional

import hashlib
import io
import logging
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import crypto
from .config import get_settings
from .db import AuditCopy, AuthenticityCheck, DocumentRecord, session_scope, utcnow

log = logging.getLogger("ocr.copies")
CEILING_DAYS = 7  # whatever the setting says
KINDS = ("document", "authenticity")
VIEWABLE = ("image/jpeg", "image/png", "image/webp", "application/pdf")  # shown in the browser as they are
STRAY_GRACE_SECONDS = 600  # a file just written whose row is not committed yet is not a stray
# A row or file dated later than now by more than this was written while the clock was ahead: it is
# destroyed, so that setting the clock back never keeps a copy beyond 7 days of real time.
FUTURE_SLACK_SECONDS = 600
_HEIC_BRANDS = (b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1")


def keep_days() -> int:
    return get_settings().audit_copy_keep_days


def sniff(data: bytes) -> str:
    """The kind of file by its first bytes, never by what the caller said it was."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[4:8] == b"ftyp" and data[8:12] in _HEIC_BRANDS:
        return "image/heic"
    if data[:5] == b"%PDF-":
        return "application/pdf"
    return "application/octet-stream"


def _path(sha: str) -> Path:
    if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        raise ValueError("bad sha256")
    return get_settings().audit_dir / f"{sha}.bin"


def _total_bytes(db: Session) -> int:
    per_file = select(AuditCopy.sha256, func.max(AuditCopy.size_bytes).label("n")).group_by(AuditCopy.sha256).subquery()
    return int(db.scalar(select(func.coalesce(func.sum(per_file.c.n), 0))) or 0)


def keep(db: Session, record_kind: str, record_ids: Iterable[str], client_id: str, data: Optional[bytes]) -> None:
    """Keep a copy of `data` for each of these lines. Never raises."""
    try:
        ids = [r for r in record_ids if r]
        days = keep_days()
        if days <= 0 or not ids or not data or record_kind not in KINDS:
            return
        cap = int(get_settings().audit_copy_max_gb * 1024 ** 3)
        if len(data) > cap:
            return
        db.connection()  # a connection first: a server too busy to give one leaves no file without its row
        sha = hashlib.sha256(data).hexdigest()
        path = _path(sha)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            os.utime(path)  # in use again: not a stray, and not old, for the housekeeping that may run now
        else:
            tmp = path.with_name(f".{sha}.{os.getpid()}.{time.monotonic_ns()}.tmp")
            tmp.write_bytes(crypto.encrypt(data, aad=sha.encode()))
            os.replace(tmp, path)
        now = utcnow()
        kind = sniff(data)
        with db.begin_nested():  # only these rows are undone when they cannot be written
            for rid in ids:
                db.add(AuditCopy(record_kind=record_kind, record_id=rid, client_id=client_id, sha256=sha,
                                 size_bytes=len(data), content_type=kind, at=now, expires_at=now + timedelta(days=days)))
            db.flush()
            if _total_bytes(db) > cap:
                _evict(db, cap, spare=sha)
    except Exception as exc:  # noqa: BLE001 - a copy never fails the call
        log.warning("an audit copy could not be kept: %s", type(exc).__name__)


def _unlink_unused(db: Session, shas: Iterable[str]) -> None:
    for sha in set(shas):
        if db.scalar(select(func.count()).select_from(AuditCopy).where(AuditCopy.sha256 == sha)) == 0:
            try:
                _path(sha).unlink(missing_ok=True)
            except (OSError, ValueError):
                log.warning("an audit copy's file could not be removed")


def _drop(db: Session, rows: list) -> int:
    if not rows:
        return 0
    shas = [r.sha256 for r in rows]
    for r in rows:
        db.delete(r)
    db.flush()
    _unlink_unused(db, shas)
    return len(rows)


def _evict(db: Session, cap: int, spare: Optional[str] = None) -> None:
    """Destroy the oldest files (by the newest line that refers to each) until the rest fit under the cap."""
    total = _total_bytes(db)
    order = db.execute(select(AuditCopy.sha256, func.max(AuditCopy.at), func.max(AuditCopy.size_bytes))
                       .group_by(AuditCopy.sha256).order_by(func.max(AuditCopy.at), AuditCopy.sha256)).all()
    for sha, _, size in order:
        if total <= cap:
            break
        if sha == spare:
            continue
        _drop(db, db.scalars(select(AuditCopy).where(AuditCopy.sha256 == sha)).all())
        total -= size or 0


def forget(db: Session, record_kind: str, record_ids: Iterable[str]) -> int:
    """The lines are gone: so are their copies."""
    ids = list(record_ids)
    if not ids:
        return 0
    return _drop(db, db.scalars(select(AuditCopy).where(AuditCopy.record_kind == record_kind,
                                                         AuditCopy.record_id.in_(ids))).all())


def _live() -> tuple:
    """What a live row is: not past its time, not older than 7 days, and not dated in the future
    (written while the clock was ahead). Measured from now, never only from the row's own dates."""
    now = utcnow()
    return (AuditCopy.expires_at > now, AuditCopy.at > _ceiling(), AuditCopy.at <= _future(),
            AuditCopy.expires_at <= now + timedelta(days=CEILING_DAYS, seconds=FUTURE_SLACK_SECONDS))


def copy_of(db: Session, record_kind: str, record_id: str) -> Optional[AuditCopy]:
    """The newest live row of a line, or None."""
    return db.scalar(select(AuditCopy).where(AuditCopy.record_kind == record_kind, AuditCopy.record_id == record_id,
                                             *_live())
                     .order_by(AuditCopy.at.desc()).limit(1))


def state(row: Optional[AuditCopy]) -> dict:
    """What the console shows of a line's copy: until when it is kept, or that it is gone."""
    if row is None:
        return {"copy": None, "copy_until": None}
    if not _path(row.sha256).exists():  # e.g. a row brought back by a restored backup: files are never in one
        return {"copy": "gone", "copy_until": None}
    return {"copy": "kept", "copy_until": min(row.expires_at, row.at + timedelta(days=CEILING_DAYS)).isoformat() + "Z"}


def states(db: Session, record_kind: str, record_ids: list) -> dict:
    """state() for many lines at once: record id -> state."""
    if not record_ids:
        return {}
    rows = db.scalars(select(AuditCopy).where(AuditCopy.record_kind == record_kind, AuditCopy.record_id.in_(record_ids),
                                              *_live())
                      .order_by(AuditCopy.at)).all()
    newest = {r.record_id: r for r in rows}
    exists: dict = {}
    out = {}
    for rid, row in newest.items():
        if row.sha256 not in exists:
            exists[row.sha256] = _path(row.sha256).exists()
        out[rid] = state(row) if exists[row.sha256] else {"copy": "gone", "copy_until": None}
    return out


def load(row: AuditCopy) -> Optional[bytes]:
    """The bytes as they were kept (as received; a PDF sent with its password, as it was opened), or
    None when the file is gone."""
    try:
        return crypto.decrypt(_path(row.sha256).read_bytes(), aad=row.sha256.encode())
    except FileNotFoundError:
        return None


def for_viewing(data: bytes, content_type: str) -> tuple:
    """(bytes, content type, inline?) to send to a browser. A HEIC photo is turned into a JPEG (the
    stored copy stays as it was); anything not a JPEG, PNG, WebP or PDF goes as a download of bytes
    the browser is told not to look into, so an uploaded SVG or HTML page can never run."""
    if content_type == "image/heic":
        try:
            import pillow_heif
            from PIL import Image
            heif = pillow_heif.open_heif(data, convert_hdr_to_8bit=True)
            img = Image.frombytes(heif.mode, heif.size, heif.data, "raw", heif.mode, heif.stride).convert("RGB")
            out = io.BytesIO()
            img.save(out, "JPEG", quality=90)
            return out.getvalue(), "image/jpeg", True
        except Exception as exc:  # noqa: BLE001
            log.warning("a HEIC copy could not be shown as JPEG: %s", type(exc).__name__)
            return data, "application/octet-stream", False
    if content_type in VIEWABLE and sniff(data) == content_type:
        return data, content_type, True
    return data, "application/octet-stream", False


def _ceiling() -> datetime:
    return utcnow() - timedelta(days=CEILING_DAYS)


def _future() -> datetime:
    return utcnow() + timedelta(seconds=FUTURE_SLACK_SECONDS)


def housekeeping() -> dict:
    """Destroy what is due: rows past expires_at, rows older than the setting allows or than 7 days
    whatever it says (all of them when it is 0), rows whose line is gone, then files no row refers to
    and files older than 7 days. Rows and files dated in the future (written while the clock was
    ahead) go too, so a clock set back never keeps a copy longer. Last, the oldest files beyond the
    size cap."""
    now = utcnow()
    days = keep_days()
    gone = 0
    with session_scope() as db:
        due = [AuditCopy.expires_at <= now, AuditCopy.at <= _ceiling(), AuditCopy.at > _future(),
               AuditCopy.expires_at > now + timedelta(days=CEILING_DAYS, seconds=FUTURE_SLACK_SECONDS)]
        due.append(AuditCopy.id.isnot(None) if days <= 0 else AuditCopy.at <= now - timedelta(days=days))
        rows = db.scalars(select(AuditCopy).where(or_(*due))).all()
        docs = select(DocumentRecord.public_id)
        checks = select(AuthenticityCheck.check_id)
        rows += db.scalars(select(AuditCopy).where(or_(
            (AuditCopy.record_kind == "document") & AuditCopy.record_id.not_in(docs),
            (AuditCopy.record_kind == "authenticity") & AuditCopy.record_id.not_in(checks),
            AuditCopy.record_kind.not_in(KINDS)))).all()
        gone += _drop(db, list({r.id: r for r in rows}.values()))
    folder = get_settings().audit_dir
    if folder.is_dir():
        with session_scope() as db:
            known = set(db.scalars(select(AuditCopy.sha256).distinct()))
        for p in folder.iterdir():
            try:
                if p.is_dir():
                    continue
                age = time.time() - p.stat().st_mtime
                ahead = age < -FUTURE_SLACK_SECONDS  # written while the clock was ahead
                sha = p.name[:-4] if p.name.endswith(".bin") else None
                if sha in known:  # in use: only a file older than the ceiling (or dated ahead) goes, with its rows
                    if age > CEILING_DAYS * 86400 or ahead:
                        p.unlink(missing_ok=True)
                        with session_scope() as db:
                            gone += _drop(db, db.scalars(select(AuditCopy).where(AuditCopy.sha256 == sha)).all())
                elif days <= 0 or age > STRAY_GRACE_SECONDS or ahead:  # no row refers to it
                    p.unlink(missing_ok=True)
            except OSError:
                log.warning("an audit copy's file could not be checked or removed")
    with session_scope() as db:
        _evict(db, int(get_settings().audit_copy_max_gb * 1024 ** 3))
    return {"removed_rows": gone}


def summary(db: Session) -> dict:
    """How many files are kept and their size: no names."""
    n = db.scalar(select(func.count(func.distinct(AuditCopy.sha256)))) or 0
    return {"files": int(n), "bytes": _total_bytes(db), "keep_days": keep_days()}
