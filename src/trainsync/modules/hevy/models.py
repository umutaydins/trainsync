"""A user's Hevy connection, their encrypted API key and their exercise links (ADR 0040).

`hevy_connections` holds the Hevy account, the status and the sync state; it is exported with the
user's data. `hevy_api_keys` holds only secrets and is never exported or logged.
`hevy_exercise_links` ties each of the user's Hevy exercise templates to a trainsync exercise, or
marks it as not tracked; it is exported and goes with the connection.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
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


class LinkOrigin(StrEnum):
    """Who decided a link (ADR 0040, "Exercise links, in detail")."""

    # The committed map of Hevy's built-in library (`builtin_map.json`).
    BUILTIN = "builtin"
    # The template sync made a custom trainsync exercise for it.
    CREATED = "created"
    # Its muscle group has no counterpart in trainsync: known, not tracked.
    UNTRACKED = "untracked"
    # A built-in template outside the map: its exercise is made when a workout first uses it.
    PENDING = "pending"
    # The user chose: an exercise they can see, or "not tracked".
    MANUAL = "manual"


class HevyExerciseLink(Base):
    """One per user and Hevy template. It cannot outlive the connection (ADR 0040)."""

    __tablename__ = "hevy_exercise_links"
    __table_args__ = (
        CheckConstraint(check_in("origin", LinkOrigin), name="origin"),
        # `builtin` and `created` have an exercise, `untracked` and `pending` have none, and
        # `manual` has either: the user's exercise, or "not tracked".
        CheckConstraint(
            "origin = 'manual' OR (origin IN ('builtin', 'created')) = (exercise_id IS NOT NULL)",
            name="exercise",
        ),
        Index("ix_hevy_exercise_links_user_id_exercise_id", "user_id", "exercise_id"),
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("hevy_connections.user_id", ondelete="CASCADE"), primary_key=True
    )
    # Text without a format check: built-in ids have 8 characters and not all are hex, custom
    # ids are UUIDs (docs/research/hevy-builtin-template-ids.md, implication 4).
    hevy_template_id: Mapped[str] = mapped_column(Text, primary_key=True)
    # Null: no trainsync exercise. A linked exercise cannot be deleted (no `ondelete`). Checked at
    # commit: the purge's one `DELETE FROM users` removes the user's exercises a cascade level
    # before the links, which hang on `hevy_connections` (ADR 0040, "Exercise links, in detail").
    exercise_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("exercises.id", deferrable=True, initially="DEFERRED")
    )
    # Hevy's values as the user's template list sent them, refreshed by every sync. `hevy_type`
    # has no check: the real API sends other names than its document
    # (docs/research/hevy-real-api-observations.md, implication 8).
    hevy_title: Mapped[str] = mapped_column(Text)
    hevy_type: Mapped[str] = mapped_column(Text)
    hevy_primary_muscle: Mapped[str | None] = mapped_column(Text)
    hevy_secondary_muscles: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default=text("'{}'")
    )
    hevy_equipment: Mapped[str | None] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(String(16))
    updated_at: Mapped[datetime] = utc_timestamp(default_now=True)
