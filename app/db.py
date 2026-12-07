from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator, Optional

from sqlalchemy import (JSON, Boolean, DateTime, ForeignKey, Index, Integer, LargeBinary, String, TypeDecorator,
                        create_engine, event)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

from . import crypto
from .config import get_settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class EncryptedJSON(TypeDecorator):
    """JSON column encrypted with the storage key (holds the text that was read)."""

    impl = LargeBinary
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> Optional[bytes]:
        return None if value is None else crypto.encrypt(json.dumps(value).encode())

    def process_result_value(self, value: Optional[bytes], dialect: Any) -> Any:
        return None if value is None else json.loads(crypto.decrypt(value))


class EncryptedBytes(TypeDecorator):
    impl = LargeBinary
    cache_ok = True

    def process_bind_param(self, value: Optional[bytes], dialect: Any) -> Optional[bytes]:
        return None if value is None else crypto.encrypt(value)

    def process_result_value(self, value: Optional[bytes], dialect: Any) -> Optional[bytes]:
        return None if value is None else crypto.decrypt(value)


class Base(DeclarativeBase):
    pass


class ApiClient(Base):
    """An app that may call the API. The key is stored hashed and shown once."""
    __tablename__ = "api_clients"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    key_prefix: Mapped[str] = mapped_column(String(16))
    webhook_url: Mapped[Optional[str]] = mapped_column(String(500))
    webhook_secret: Mapped[Optional[bytes]] = mapped_column(EncryptedBytes)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Job(Base):
    """A file queued for reading. The file is deleted once read; the result is
    kept encrypted until the retention period ends or the client deletes it."""
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("api_clients.id"), index=True)
    external_ref: Mapped[Optional[str]] = mapped_column(String(200), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True, default="queued")  # queued|processing|completed|failed
    options: Mapped[Optional[dict]] = mapped_column(JSON)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    pages: Mapped[Optional[int]] = mapped_column(Integer)  # pages read
    result: Mapped[Optional[dict]] = mapped_column(EncryptedJSON)
    error: Mapped[Optional[str]] = mapped_column(String(60))  # machine readable code, no content
    error_message: Mapped[Optional[str]] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    result_purged: Mapped[bool] = mapped_column(Boolean, default=False)

    client: Mapped[ApiClient] = relationship()


class Usage(Base):
    """One row per reading: counts only, never file names or text."""
    __tablename__ = "usage"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("api_clients.id"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    kind: Mapped[str] = mapped_column(String(10))  # sync | job
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    pages: Mapped[int] = mapped_column(Integer, default=0)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)


class Seen(Base):
    """A document that has come in before, remembered as a hash only: of the file,
    or of what identifies its content (issuer, number, total). No text is kept."""
    __tablename__ = "seen"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("api_clients.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # file | content
    digest: Mapped[str] = mapped_column(String(64), index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class Correction(Base):
    """A value a person corrected, kept so the same misreading is put right next time. The text is
    stored encrypted; `match` is a hash of the kind, the field and the misread value."""
    __tablename__ = "corrections"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("api_clients.id"), index=True)
    match: Mapped[str] = mapped_column(String(64), index=True)
    detail: Mapped[dict] = mapped_column(EncryptedJSON)  # document_type, field, original, corrected
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Route(Base):
    """Where a client's finished jobs of one kind of document are announced, instead of its usual webhook."""
    __tablename__ = "routes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("api_clients.id"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    url: Mapped[str] = mapped_column(String(500))


class DocumentRecord(Base):
    """One line for every document read: when, for which client, how, and what kind of document
    it was found to be. Nothing of the document's content is kept here."""
    __tablename__ = "documents"
    # a client's lines by its own reference: an index on external_ref alone is not the one SQLite takes
    __table_args__ = (Index("ix_documents_client_ref", "client_id", "external_ref"),)
    # the order the lines were written in. Never shown to a client: it counts every client's lines
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(String(40), unique=True, index=True)  # the handle a client sees
    client_id: Mapped[str] = mapped_column(ForeignKey("api_clients.id"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)  # old lines are removed by it
    kind: Mapped[str] = mapped_column(String(10))  # sync | job
    job_id: Mapped[Optional[str]] = mapped_column(String(40), index=True)  # a job's lines go when the job is deleted
    external_ref: Mapped[Optional[str]] = mapped_column(String(200))
    document_type: Mapped[Optional[str]] = mapped_column(String(40), index=True)  # None: not recognised
    pages: Mapped[int] = mapped_column(Integer, default=0)


class AuthenticityCheck(Base):
    """One line for every POST /v1/authenticity/check, for the owner to judge the checks while they run in
    shadow mode: the answer's status and reason codes, never the picture, its text or anything read from it."""
    __tablename__ = "authenticity_checks"
    check_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("api_clients.id"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    input_sha256: Mapped[str] = mapped_column(String(64), index=True)
    document_type: Mapped[Optional[str]] = mapped_column(String(40))
    side: Mapped[Optional[str]] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), index=True)  # clear | suspicious | inconclusive
    reasons: Mapped[str] = mapped_column(String(300), default="")  # reason codes, comma separated
    policy_version: Mapped[str] = mapped_column(String(40))
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)


class AuditCopy(Base):
    """A copy of the file behind one line of the record of documents read (record_kind "document",
    record_id its public_id) or of one authenticity check ("authenticity", its check_id), for the owner
    to look at. The file itself is encrypted at data_dir/audit/<sha256>.bin, one per distinct content,
    shared by every line that refers to it, and destroyed at expires_at (7 days at most)."""
    __tablename__ = "audit_copies"
    __table_args__ = (Index("ix_audit_copies_record", "record_kind", "record_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    record_kind: Mapped[str] = mapped_column(String(20))  # document | authenticity
    record_id: Mapped[str] = mapped_column(String(40))
    client_id: Mapped[str] = mapped_column(String(40), index=True)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    content_type: Mapped[str] = mapped_column(String(60))
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class AdminUser(Base):
    """A person who may use the console with a token of their own. role: admin, or viewer (may look and try, not change)."""
    __tablename__ = "admin_users"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    role: Mapped[str] = mapped_column(String(10), default="viewer")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AdminPassword(Base):
    """A username and password for a console user (the password hashed with scrypt). A table of
    its own, so that installed databases need no change to the users they already hold."""
    __tablename__ = "admin_passwords"
    username: Mapped[str] = mapped_column(String(60), primary_key=True)  # lower case
    user_id: Mapped[str] = mapped_column(ForeignKey("admin_users.id"), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class AdminTotp(Base):
    """The second step of a console user's sign-in: the secret their authenticator app holds,
    encrypted. confirmed: they have proved the app shows the right codes. last_step: the last
    code used, so the same code cannot be used twice."""
    __tablename__ = "admin_totp"
    user_id: Mapped[str] = mapped_column(ForeignKey("admin_users.id"), primary_key=True)
    secret: Mapped[bytes] = mapped_column(LargeBinary)
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    last_step: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Audit(Base):
    """What was done in the console and when. Names and ids only, never keys or document content."""
    __tablename__ = "audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    action: Mapped[str] = mapped_column(String(40))
    target: Mapped[Optional[str]] = mapped_column(String(160))
    origin: Mapped[Optional[str]] = mapped_column(String(60))  # the address the request came from


_engine = None
_Session: Optional[sessionmaker] = None


def init_db() -> None:
    global _engine, _Session
    s = get_settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    s.inputs_dir.mkdir(parents=True, exist_ok=True)
    url = s.db_url
    kwargs: dict[str, Any] = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
    _engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(_engine, "connect")
        def _pragmas(conn, _):  # noqa: ANN001
            cur = conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

    Base.metadata.create_all(_engine)
    _Session = sessionmaker(_engine, expire_on_commit=False)


@contextmanager
def session_scope() -> Iterator[Session]:
    assert _Session is not None, "init_db() not called"
    db = _Session()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_db() -> Iterator[Session]:
    with session_scope() as db:
        yield db
