"""The health ingest token of a user (P9.2, ADR 0049): one row for each user who has one. And the
imports of an Apple Health export (P9.3, ADR 0050): one row per import, with its state and counts;
the file itself lies in the import's directory of `HEALTH_IMPORT_DIR`, never in a table."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    LargeBinary,
    SmallInteger,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from trainsync.core.orm import Base, check_in, owner_id, utc_timestamp


class HealthIngestToken(Base):
    """What the user's Shortcut sends with `POST /v1/health/ingest`, as its SHA-256 and found by
    it. The row is exported with the user's data, without the hash."""

    __tablename__ = "health_ingest_tokens"
    # 32 bytes and nothing else: the token itself (43 characters) cannot be stored by mistake.
    __table_args__ = (CheckConstraint("octet_length(token_hash) = 32", name="token_hash"),)

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    created_at: Mapped[datetime] = utc_timestamp(default_now=True)
    # Both start anew with a new token: they say whether this one works.
    last_request_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
    last_data_at: Mapped[datetime | None] = utc_timestamp(nullable=True)


class ImportState(StrEnum):
    """Where an import stands (P9.3). The first three have not ended: the import's file and token
    exist while it is in one of them."""

    UPLOADING = "uploading"  # pieces arrive, until the last one or 24 hours after the open
    QUEUED = "queued"  # the whole file is there; the read is queued
    READING = "reading"  # the worker reads the file, and then writes what it read
    DONE = "done"
    FAILED = "failed"  # `error` says why
    CANCELLED = "cancelled"  # by the user, or with the account
    EXPIRED = "expired"  # the upload did not end within 24 hours of the open


OPEN_STATES = (ImportState.UPLOADING, ImportState.QUEUED, ImportState.READING)
ENDED_STATES = (ImportState.DONE, ImportState.FAILED, ImportState.CANCELLED, ImportState.EXPIRED)
# Reads of one file: a fourth claim fails the import (`stopped_too_often`).
MAX_READS = 3


class ImportFault(StrEnum):
    """Why an import failed: the file, or the system (the last two). The texts are in
    `import_schemas.py`."""

    NOT_A_ZIP = "not_a_zip"
    ENCRYPTED = "encrypted"
    TOO_MANY_MEMBERS = "too_many_members"
    NO_HEALTH_FILE = "no_health_file"
    SEVERAL_HEALTH_FILES = "several_health_files"
    XML_TOO_LARGE = "xml_too_large"
    RATIO = "ratio"
    DAMAGED_ZIP = "damaged_zip"
    DAMAGED_IOS16 = "damaged_ios16"
    DAMAGED = "damaged"
    NO_HEALTH_DATA = "no_health_data"
    TOKEN_TOO_LONG = "token_too_long"  # noqa: S105  (an XML token of the file, not a secret)
    TOO_DEEP = "too_deep"
    STOPPED_TOO_OFTEN = "stopped_too_often"
    WORKER_STOPPED = "worker_stopped"


def _state_in(states: tuple[ImportState, ...]) -> str:
    return "state IN (" + ", ".join(f"'{state.value}'" for state in states) + ")"


class HealthImport(Base):
    """One import of one export file of a user's. The token of its upload is stored as its
    SHA-256 alone, and only while the import has not ended. The row is exported with the user's
    data, without the hash, and goes with the account. The routes open it, count its pieces,
    cancel it and give it a new token; the worker reads its file (`import_job.py`), and the sweep
    ends what ran out or stopped and deletes a row 30 days after it ended (`import_sweep.py`)."""

    __tablename__ = "health_imports"
    __table_args__ = (
        CheckConstraint(check_in("state", ImportState), name="state"),
        # 32 bytes and nothing else: the token itself (43 characters) cannot be stored by mistake.
        CheckConstraint("token_hash IS NULL OR octet_length(token_hash) = 32", name="token_hash"),
        CheckConstraint("size_bytes > 0", name="size_bytes"),
        CheckConstraint("received_bytes BETWEEN 0 AND size_bytes", name="received_bytes"),
        # The bytes of the upload the reader has gone through.
        CheckConstraint("read_bytes BETWEEN 0 AND size_bytes", name="read_bytes"),
        CheckConstraint(f"attempts BETWEEN 0 AND {MAX_READS + 1}", name="attempts"),
        CheckConstraint("jsonb_typeof(counts) = 'object'", name="counts"),
        CheckConstraint(f"error IS NULL OR {check_in('error', ImportFault)}", name="error"),
        # An import that has ended has no token, and one that has not has its token.
        CheckConstraint(
            f"(token_hash IS NOT NULL) = ({_state_in(OPEN_STATES)})", name="open_token"
        ),
        CheckConstraint(f"(finished_at IS NOT NULL) = ({_state_in(ENDED_STATES)})", name="ended"),
        CheckConstraint("(error IS NOT NULL) = (state = 'failed')", name="failed"),
        # Only a whole file is queued, read or done.
        CheckConstraint(
            "state NOT IN ('queued', 'reading', 'done') OR received_bytes = size_bytes",
            name="whole",
        ),
        # The list: a user's imports newest first, by id.
        Index("ix_health_imports_user_id_id", "user_id", "id"),
        # At most one import of a user's that has not ended.
        Index(
            "uq_health_imports_open_user",
            "user_id",
            unique=True,
            postgresql_where=text(_state_in(OPEN_STATES)),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = owner_id()
    state: Mapped[str] = mapped_column(String(12), server_default=text("'uploading'"))
    token_hash: Mapped[bytes | None] = mapped_column(LargeBinary(32), unique=True)
    # The bytes of the file, as the open named them.
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    # The bytes stored so far, in one piece from the start of the file.
    received_bytes: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    read_bytes: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    # Claims of the read: a worker stopped or killed during one reads the file again.
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    # What the read stored and left out, by kind and by code (`ImportCounts`); never a name, a
    # value or a date from the file.
    counts: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    error: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = utc_timestamp(default_now=True)
    # The end of the upload, and of its token: 24 hours after the open.
    expires_at: Mapped[datetime] = utc_timestamp()
    uploaded_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
    started_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
    heartbeat_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
    finished_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
