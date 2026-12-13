"""The per-user data version behind the statistics cache (ADR 0038), and goals (ADR 0042).

A row trigger on every table in `VERSIONED_TABLES` bumps the user's version on each insert,
update and delete (migrations 0018 and 0024), so a cached result keyed by the version is never
read again once the user's data changed, whoever changed it.
"""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from trainsync.core.orm import Base, check_in, owner_id, utc_timestamp
from trainsync.modules.body.models import kind_case

# The tables the statistics read. A new one needs the trigger in its migration
# (tests/integration/modules/stats/test_stats_cache.py checks the database against this list).
VERSIONED_TABLES = (
    "activities",
    "workouts",
    "workout_sets",
    "exercises",
    "programs",
    "program_days",
    "program_exercises",
    "food_logs",
    "nutrition_profile",
    "body_measurements",
    "goals",
    "daily_checkins",
)


class UserDataVersion(Base):
    __tablename__ = "user_data_versions"

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))


class GoalKind(StrEnum):
    WEIGHT = "weight"  # trend weight, kg
    BODY_FAT_PCT = "body_fat_pct"  # trend body fat, %
    E1RM = "e1rm"  # best estimated one-rep max of one exercise per local day, kg
    WEEKLY_VOLUME = "weekly_volume"  # tonnage of working sets per ISO week, kg
    RUNNING_KM = "running_km"  # distance of the `run` sport group per ISO week, km


GOAL_UNITS: dict[GoalKind, str] = {
    GoalKind.WEIGHT: "kg",
    GoalKind.BODY_FAT_PCT: "%",
    GoalKind.E1RM: "kg",
    GoalKind.WEEKLY_VOLUME: "kg",
    GoalKind.RUNNING_KM: "km",
}
# Exclusive upper bounds of a target; every target is above 0.
GOAL_LIMITS: dict[GoalKind, int] = {
    GoalKind.WEIGHT: 500,
    GoalKind.BODY_FAT_PCT: 100,
    GoalKind.E1RM: 1000,
    GoalKind.WEEKLY_VOLUME: 1_000_000,
    GoalKind.RUNNING_KM: 1000,
}


class Goal(Base):
    """A user's goal. At most one active goal per kind, and per exercise for `e1rm`; the start
    value is computed from the data, never stored (ADR 0042)."""

    __tablename__ = "goals"
    __table_args__ = (
        CheckConstraint(check_in("kind", GoalKind), name="kind"),
        CheckConstraint(f"(kind = '{GoalKind.E1RM}') = (exercise_id IS NOT NULL)", name="exercise"),
        CheckConstraint(f"target > 0 AND target < {kind_case(GOAL_LIMITS)}", name="target"),
        Index(
            "uq_goals_active_kind",
            "user_id",
            "kind",
            unique=True,
            postgresql_where=text("active AND exercise_id IS NULL"),
        ),
        Index(
            "uq_goals_active_exercise",
            "user_id",
            "exercise_id",
            unique=True,
            postgresql_where=text("active AND exercise_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = owner_id(index=True)
    kind: Mapped[str] = mapped_column(String(16))
    target: Mapped[Decimal] = mapped_column(Numeric(9, 2))
    target_date: Mapped[date | None] = mapped_column(Date)
    # A plain key: `goals` and `exercises` both hang on `users`, so a purge passes (0024).
    exercise_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("exercises.id"))
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime] = utc_timestamp(default_now=True)
    updated_at: Mapped[datetime] = utc_timestamp(default_now=True)
