"""Exercises, programs and their versions, workouts and sets (Phase 6, ADR 0017, ADR 0043). Body
weight is in `modules/body` since P9.1 (ADR 0042)."""

import uuid
from datetime import datetime, time
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from trainsync.core.orm import Base, check_in, owner_id, utc_timestamp


class Equipment(StrEnum):
    BARBELL = "barbell"
    DUMBBELL = "dumbbell"
    MACHINE = "machine"
    CABLE = "cable"
    BODYWEIGHT = "bodyweight"
    KETTLEBELL = "kettlebell"
    BAND = "band"


class Muscle(StrEnum):
    CHEST = "chest"
    BACK = "back"
    SHOULDERS = "shoulders"
    BICEPS = "biceps"
    TRICEPS = "triceps"
    FOREARMS = "forearms"
    QUADS = "quads"
    HAMSTRINGS = "hamstrings"
    GLUTES = "glutes"
    CALVES = "calves"
    CORE = "core"


LOWER_BODY = frozenset({Muscle.QUADS, Muscle.HAMSTRINGS, Muscle.GLUTES, Muscle.CALVES})


class MovementPattern(StrEnum):
    """What the program generator (P6.3) picks exercises by; null for custom exercises."""

    SQUAT = "squat"
    HINGE = "hinge"
    LUNGE = "lunge"
    HORIZONTAL_PUSH = "horizontal_push"
    VERTICAL_PUSH = "vertical_push"
    HORIZONTAL_PULL = "horizontal_pull"
    VERTICAL_PULL = "vertical_pull"
    CHEST_FLY = "chest_fly"
    LATERAL_RAISE = "lateral_raise"
    REAR_DELT = "rear_delt"
    BICEPS = "biceps"
    TRICEPS = "triceps"
    KNEE_EXTENSION = "knee_extension"
    KNEE_FLEXION = "knee_flexion"
    CALF_RAISE = "calf_raise"
    CORE = "core"


class ProgramGoal(StrEnum):
    STRENGTH = "strength"
    HYPERTROPHY = "hypertrophy"
    GENERAL = "general"


class Progression(StrEnum):
    DOUBLE = "double"  # add weight once every set hits rep_max (P6.3)
    NONE = "none"


class WorkoutSource(StrEnum):
    """Who owns a workout (P9.14, ADR 0040)."""

    APP = "app"  # logged here
    HEVY = "hevy"  # imported from Hevy (`hevy_workouts`): read-only here


class ChangeSource(StrEnum):
    """Who made a program version (P9.4, ADR 0043)."""

    USER = "user"  # the user: create, edit, revert
    ENGINE = "engine"  # a proposal of the weekly review, approved or applied as minor (P9.5)
    LLM = "llm"  # a draft of the language model that the user approved (P9.7, ADR 0047)


# A version's free text, and the stored snapshot's size in bytes of its JSON text (P9.4).
MAX_REASON_LENGTH = 500
MAX_SNAPSHOT_BYTES = 65536


class Exercise(Base):
    __tablename__ = "exercises"
    __table_args__ = (
        CheckConstraint(check_in("primary_muscle", Muscle), name="primary_muscle"),
        CheckConstraint(check_in("equipment", Equipment), name="equipment"),
        CheckConstraint(
            f"movement_pattern IS NULL OR {check_in('movement_pattern', MovementPattern)}",
            name="movement_pattern",
        ),
        # Built-in slugs are unique; a custom slug is unique among its owner's exercises.
        Index(
            "uq_exercises_shared_slug",
            "slug",
            unique=True,
            postgresql_where=text("user_id IS NULL"),
        ),
        UniqueConstraint("user_id", "slug", name="uq_exercises_user_slug"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # Null for the built-in library (shared); a custom exercise belongs to its creator.
    user_id: Mapped[int | None] = owner_id(nullable=True)
    slug: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(Text)
    primary_muscle: Mapped[str] = mapped_column(String(16))
    secondary_muscles: Mapped[list[str]] = mapped_column(
        ARRAY(String(16)), server_default=text("'{}'")
    )
    equipment: Mapped[str] = mapped_column(String(16))
    movement_pattern: Mapped[str | None] = mapped_column(String(32))
    is_custom: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = utc_timestamp(default_now=True)


class Program(Base):
    __tablename__ = "programs"
    __table_args__ = (
        CheckConstraint(check_in("goal", ProgramGoal), name="goal"),
        CheckConstraint("days_per_week BETWEEN 1 AND 7", name="days_per_week"),
        CheckConstraint("weeks >= 1", name="weeks"),
        CheckConstraint("current_version >= 1", name="current_version"),
        # At most one active program per user.
        Index("uq_programs_active", "user_id", unique=True, postgresql_where=text("active")),
        Index("ix_programs_user_id", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = owner_id()
    name: Mapped[str] = mapped_column(Text)
    goal: Mapped[str] = mapped_column(String(16))
    days_per_week: Mapped[int] = mapped_column(Integer)
    weeks: Mapped[int] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = utc_timestamp(default_now=True)
    # The latest version's number, and the counter a writer raises under this row's lock
    # (ADR 0043). No server default: a program inserted without its first version fails here.
    current_version: Mapped[int] = mapped_column(Integer)


class ProgramDay(Base):
    __tablename__ = "program_days"
    __table_args__ = (
        UniqueConstraint("program_id", "day_index"),
        CheckConstraint("weekday IS NULL OR weekday BETWEEN 0 AND 6", name="weekday"),
        Index("ix_program_days_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = owner_id()
    program_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("programs.id", ondelete="CASCADE")
    )
    day_index: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text)
    # When the coach expects this day (P6.11, ADR 0030): weekday 0 = Monday, local start time
    # (CHECKIN_TZ). Null = the default spread by days_per_week and WORKOUT_REMINDER_TIME.
    weekday: Mapped[int | None] = mapped_column(Integer)
    start_time: Mapped[time | None] = mapped_column(Time)


class ProgramExercise(Base):
    __tablename__ = "program_exercises"
    __table_args__ = (
        CheckConstraint(check_in("progression", Progression), name="progression"),
        CheckConstraint("sets >= 1 AND rep_min >= 1 AND rep_max >= rep_min", name="sets_reps"),
        CheckConstraint("rest_seconds >= 0", name="rest_seconds"),
        Index("ix_program_exercises_day_position", "program_day_id", "position"),
        Index("ix_program_exercises_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = owner_id()
    program_day_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("program_days.id", ondelete="CASCADE")
    )
    exercise_id: Mapped[int] = mapped_column(Integer, ForeignKey("exercises.id"))
    position: Mapped[int] = mapped_column(Integer)
    sets: Mapped[int] = mapped_column(Integer)
    rep_min: Mapped[int] = mapped_column(Integer)
    rep_max: Mapped[int] = mapped_column(Integer)
    rest_seconds: Mapped[int] = mapped_column(Integer)
    start_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    progression: Mapped[str] = mapped_column(String(16), server_default=text("'double'"))


class ProgramVersion(Base):
    """One per change of a program's content: the whole content after it (P9.4, ADR 0043).

    Never changed once written; it goes only with its program or its account."""

    __tablename__ = "program_versions"
    __table_args__ = (
        # Also the backstop of the program row lock: two writers never get one number.
        UniqueConstraint("program_id", "version"),
        CheckConstraint("version >= 1", name="version"),
        CheckConstraint(check_in("change_source", ChangeSource), name="change_source"),
        CheckConstraint(
            "restored_version IS NULL OR (restored_version >= 1 AND restored_version < version)",
            name="restored_version",
        ),
        CheckConstraint(
            f"reason IS NULL OR char_length(reason) <= {MAX_REASON_LENGTH}", name="reason"
        ),
        CheckConstraint(
            "jsonb_typeof(snapshot) = 'object' AND "
            f"octet_length(snapshot::text) <= {MAX_SNAPSHOT_BYTES}",
            name="snapshot",
        ),
        Index("ix_program_versions_user_id", "user_id", "program_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = owner_id()
    program_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("programs.id", ondelete="CASCADE")
    )
    version: Mapped[int] = mapped_column(Integer)
    # `ProgramSnapshot` of `program_snapshot.py` as JSON: format 1, no ids.
    snapshot: Mapped[dict[str, Any]]
    change_source: Mapped[str] = mapped_column(String(16))
    # The user's words, or the ids of the rules an applied proposal came from: never logged.
    reason: Mapped[str | None] = mapped_column(Text)
    # A revert: the number whose content it restored.
    restored_version: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = utc_timestamp(default_now=True)


class Workout(Base):
    __tablename__ = "workouts"
    __table_args__ = (
        CheckConstraint(check_in("source", WorkoutSource), name="source"),
        Index("ix_workouts_started_at", "user_id", text("started_at DESC"), "id"),
        # Client-generated per user: a retried start is one workout (ADR 0017, 0035).
        UniqueConstraint("user_id", "client_id", name="uq_workouts_user_client_id"),
        Index(
            "ix_workouts_program_version_id",
            "program_version_id",
            postgresql_where=text("program_version_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = owner_id()
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    program_day_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("program_days.id", ondelete="SET NULL")
    )
    # The program version current when the workout started; a later change never moves it.
    # Null for a free, an imported and an earlier workout (P9.4, ADR 0043).
    program_version_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("program_versions.id", ondelete="SET NULL")
    )
    started_at: Mapped[datetime] = utc_timestamp()
    ended_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
    notes: Mapped[str] = mapped_column(Text, server_default=text("''"))
    # A link to a synced activity, not a foreign key: activities can be deleted and re-synced.
    strava_activity_id: Mapped[int | None] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(16), server_default=text("'app'"))


class WorkoutSet(Base):
    """`client_id` is generated by the client, so a retried or double-tapped log is one row."""

    __tablename__ = "workout_sets"
    __table_args__ = (
        CheckConstraint("reps BETWEEN 0 AND 100", name="reps"),
        CheckConstraint("weight_kg BETWEEN 0 AND 500", name="weight_kg"),
        CheckConstraint("rpe IS NULL OR rpe BETWEEN 1 AND 10", name="rpe"),
        CheckConstraint("rest_seconds IS NULL OR rest_seconds >= 0", name="rest_seconds"),
        Index("ix_workout_sets_workout_id", "workout_id", "exercise_id", "set_index"),
        Index("ix_workout_sets_exercise_completed_at", "user_id", "exercise_id", "completed_at"),
        Index("ix_workout_sets_user_completed_at", "user_id", "completed_at"),
        UniqueConstraint("user_id", "client_id", name="uq_workout_sets_user_client_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = owner_id()
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    workout_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("workouts.id", ondelete="CASCADE")
    )
    exercise_id: Mapped[int] = mapped_column(Integer, ForeignKey("exercises.id"))
    set_index: Mapped[int] = mapped_column(Integer)
    reps: Mapped[int] = mapped_column(Integer)
    weight_kg: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    rpe: Mapped[Decimal | None] = mapped_column(Numeric(3, 1))
    is_warmup: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    completed_at: Mapped[datetime] = utc_timestamp()
    # Actual rest before this set, as measured by the client.
    rest_seconds: Mapped[int | None] = mapped_column(Integer)
