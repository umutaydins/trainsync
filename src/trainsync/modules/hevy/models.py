"""A user's Hevy connection, their encrypted API key and their exercise links (ADR 0040).

`hevy_connections` holds the Hevy account, the status and the sync state; it is exported with the
user's data. `hevy_api_keys` holds only secrets and is never exported or logged.
`hevy_exercise_links` ties each of the user's Hevy exercise templates to a trainsync exercise, or
marks it as not tracked; it is exported and goes with the connection.
`hevy_workouts` keeps each of the user's Hevy workouts as Hevy sent it, with the `workouts` row it
is projected into and the sets that could not be stored, by reason (P9.14); it is exported and
goes with the connection.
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
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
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
    # The last body measurement read that wrote; null: the next one reads every page (P9.16).
    body_synced_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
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


class SkipReason(StrEnum):
    """Why a Hevy set is not stored in `workout_sets`: the keys of `hevy_workouts.skipped`.

    In the order a set is tested; the first rule it fails names it (ADR 0040, "Workout import,
    in detail"). A table's vocabulary, so `training` and `sync` read it as they read the table.
    """

    # The template has no link yet: the template sync repairs it (P9.14, R10).
    NO_LINK = "no_link"
    # The link's type is a name the projection does not know.
    UNKNOWN_TYPE = "unknown_type"
    # A known type that is not weight x reps: duration, distance and the like.
    NOT_PROJECTED_TYPE = "not_projected_type"
    NO_REPS = "no_reps"
    # Below 0 or above 100, which `workout_sets` refuses.
    REPS_OUT_OF_RANGE = "reps_out_of_range"
    # Below 0 or above 500 kg after rounding to 0.01 kg, which `workout_sets` refuses.
    WEIGHT_OUT_OF_RANGE = "weight_out_of_range"
    # It would be stored, but the template stands for no trainsync exercise.
    UNTRACKED = "untracked"


class HevyWorkout(Base):
    """One per user and Hevy workout: the raw copy and its projection (P9.14, ADR 0040)."""

    __tablename__ = "hevy_workouts"
    __table_args__ = (
        CheckConstraint("projected_sets >= 0", name="projected_sets"),
        CheckConstraint("jsonb_typeof(skipped) = 'object'", name="skipped"),
    )

    # Hangs on the connection, like the links: a disconnect removes it (ADR 0040).
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("hevy_connections.user_id", ondelete="CASCADE"), primary_key=True
    )
    # Hevy's id, without a format check.
    hevy_workout_id: Mapped[str] = mapped_column(Text, primary_key=True)
    # The workout it is projected into; every Hevy workout has one, also with no set stored. A
    # cascade, so the purge reaches this row through `workouts` too and needs no deferred key.
    workout_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("workouts.id", ondelete="CASCADE"), unique=True
    )
    # The workout as Hevy sent it (`Workout.raw()`): the user's titles and notes, never logged.
    raw: Mapped[dict[str, Any]]
    # The workout's `updated_at` at Hevy: an event older than this changes nothing.
    hevy_updated_at: Mapped[datetime] = utc_timestamp()
    projected_sets: Mapped[int] = mapped_column(Integer)
    # A `SkipReason` value to a count above 0; reasons that did not occur are absent.
    skipped: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # When the row last changed.
    synced_at: Mapped[datetime] = utc_timestamp(default_now=True)
