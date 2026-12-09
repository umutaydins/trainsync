"""A user's Hevy connection and their encrypted API key (ADR 0040).

`hevy_connections` holds the Hevy account, the status and the sync state; it is exported with the
user's data. `hevy_api_keys` holds only secrets and is never exported or logged.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, LargeBinary, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from trainsync.core.orm import Base, check_in, utc_timestamp


class HevyStatus(StrEnum):
    ACTIVE = "active"
    # Hevy refused the stored key: the user's Hevy jobs pause until a new key is saved.
    INVALID = "invalid"
    # The key is gone and `hevy_disconnect` is about to delete the user's Hevy rows.
    DISCONNECTING = "disconnecting"


class HevyConnection(Base):
    """One per user, and one user per Hevy account."""

    __tablename__ = "hevy_connections"
    __table_args__ = (CheckConstraint(check_in("status", HevyStatus), name="status"),)

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    hevy_user_id: Mapped[str] = mapped_column(Text, unique=True)
    username: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), server_default=text("'active'"))
    push_routines: Mapped[bool] = mapped_column(server_default=text("false"))
    connected_at: Mapped[datetime] = utc_timestamp(default_now=True)
    backfill_started_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
    backfill_cursor: Mapped[dict[str, Any] | None]
    backfill_finished_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
    events_since: Mapped[datetime | None] = utc_timestamp(nullable=True)
    last_synced_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
    last_webhook_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
    # A fixed word such as `invalid_key`, never a text from Hevy.
    last_error: Mapped[str | None] = mapped_column(Text)


class HevyApiKey(Base):
    """The user's Hevy API key, encrypted with `TokenCipher`. A secret table: never exported."""

    __tablename__ = "hevy_api_keys"

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("hevy_connections.user_id", ondelete="CASCADE"), primary_key=True
    )
    api_key_enc: Mapped[bytes] = mapped_column(LargeBinary)
    # SHA-256 of the webhook secret trainsync issues (P9.15).
    webhook_secret_hash: Mapped[bytes | None] = mapped_column(LargeBinary(32), unique=True)
