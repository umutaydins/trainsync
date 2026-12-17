"""Requests and answers of `/v1/goals` (P9.1, ADR 0042)."""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from trainsync.modules.body.schemas import Number
from trainsync.modules.stats.models import GOAL_LIMITS, GOAL_UNITS, Goal, GoalKind

TARGET_DESCRIPTION = (
    "In the kind's unit (weight, e1rm and weekly_volume kg, body_fat_pct %, running_km km), above "
    "0 and below the kind's limit: weight 500, body_fat_pct 100, e1rm 1000, weekly_volume "
    "1000000, running_km 1000"
)
GOAL_EXAMPLE: dict[str, Any] = {
    "id": 7,
    "kind": "e1rm",
    "unit": "kg",
    "target": 120.0,
    "target_date": "2027-03-31",
    "exercise_id": 3,
    "active": True,
    "created_at": "2026-10-01T08:00:00Z",
    "updated_at": "2026-10-01T08:00:00Z",
}


def target_error(kind: GoalKind, target: Decimal) -> str | None:
    """Why `target` cannot be a target of `kind`, or None when it can (the one place of the
    rule; the field's own bounds hold the largest limit)."""
    limit = GOAL_LIMITS[kind]
    return f"a {kind.value} target must be below {limit}" if target >= limit else None


class GoalStatus(StrEnum):
    OK = "ok"
    ACHIEVED = "achieved"  # the current value reached the target
    INSUFFICIENT_DATA = "insufficient_data"  # no current value, or fewer than 2 points


class GoalIn(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {"kind": "e1rm", "target": 120, "target_date": "2027-03-31", "exercise_id": 3}
            ]
        },
    )

    kind: GoalKind
    target: Decimal = Field(
        gt=0, lt=max(GOAL_LIMITS.values()), decimal_places=2, description=TARGET_DESCRIPTION
    )
    target_date: date | None = Field(default=None, description="Optional: the date to reach it")
    exercise_id: int | None = Field(
        default=None,
        description="Required for `e1rm`, refused for the other kinds: a built-in exercise or one "
        "of yours",
    )

    @model_validator(mode="after")
    def _fits_the_kind(self) -> Self:
        if (problem := target_error(self.kind, self.target)) is not None:
            raise ValueError(problem)
        if (self.kind is GoalKind.E1RM) != (self.exercise_id is not None):
            raise ValueError("exercise_id is required for e1rm and refused for the other kinds")
        return self


class GoalPatch(BaseModel):
    """Only the fields sent change; `kind` and `exercise_id` never do."""

    model_config = ConfigDict(
        extra="forbid", json_schema_extra={"examples": [{"target": 77.5, "active": True}]}
    )

    target: Decimal | None = Field(
        default=None,
        gt=0,
        lt=max(GOAL_LIMITS.values()),
        decimal_places=2,
        description=f"{TARGET_DESCRIPTION}; checked against the goal's kind",
    )
    target_date: date | None = Field(default=None, description="null clears it")
    active: bool | None = Field(
        default=None, description="At most one active goal per kind, or per exercise for e1rm"
    )

    @field_validator("target", "active", mode="before")
    @classmethod
    def _not_null(cls, value: object) -> object:
        """Omitted leaves the field as it is; an explicit null is refused (only `target_date`
        clears). A validator of an omitted field does not run."""
        if value is None:
            raise ValueError("send a value or leave the field out")
        return value


class GoalOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [GOAL_EXAMPLE]})

    id: int
    kind: GoalKind
    unit: str = Field(description="Fixed per kind: kg, % or km")
    target: Number
    target_date: date | None
    exercise_id: int | None = Field(description="The exercise of an `e1rm` goal; null otherwise")
    active: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, goal: Goal) -> Self:
        kind = GoalKind(goal.kind)
        return cls(
            id=goal.id,
            kind=kind,
            unit=GOAL_UNITS[kind],
            target=goal.target,
            target_date=goal.target_date,
            exercise_id=goal.exercise_id,
            active=goal.active,
            created_at=goal.created_at,
            updated_at=goal.updated_at,
        )


class GoalList(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [GOAL_EXAMPLE]}]})

    items: list[GoalOut] = Field(description="By `id`")


class GoalPointOut(BaseModel):
    date: date
    value: Number


class GoalProgressOut(BaseModel):
    """The weight fixture of the plan (`docs/log/P9.1-brief.md`, 3.5 a) is the example."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "goal_id": 7,
                    "kind": "weight",
                    "unit": "kg",
                    "as_of": "2026-10-29",
                    "status": "ok",
                    "target": 78.0,
                    "target_date": "2026-12-31",
                    "start": 80.0,
                    "current": 79.83,
                    "progress_pct": 8.5,
                    "rate_per_week": -0.06,
                    "projected_value": 79.3,
                    "projected_date": "2027-06-02",
                    "on_track": False,
                    "points": [
                        {"date": "2026-10-02", "value": 80.1},
                        {"date": "2026-10-04", "value": 79.99},
                        {"date": "2026-10-08", "value": 79.98},
                        {"date": "2026-10-09", "value": 80.03},
                        {"date": "2026-10-29", "value": 79.83},
                    ],
                }
            ]
        }
    )

    goal_id: int
    kind: GoalKind
    unit: str
    as_of: date = Field(description="Today in your time zone")
    status: GoalStatus
    target: Number
    target_date: date | None
    start: Number | None = Field(
        description="The kind's value as of the day the goal was created; null if none"
    )
    current: Number | None = Field(description="The kind's value as of `as_of`; null if none")
    progress_pct: Number | None = Field(
        description="(start - current) / (start - target) x 100, not clamped; null without start "
        "or current, or when start equals target"
    )
    rate_per_week: Number | None = Field(
        description="The slope of a least-squares line through `points`, per week; null with "
        "`insufficient_data` or with fewer than 2 points"
    )
    projected_value: Number | None = Field(
        description="`current` plus the line's slope per day times the days from the day of "
        "`current` (the last day with a value; for weekly kinds the Monday of the last complete "
        "week) to `target_date`; null without a target date or a rate"
    )
    projected_date: date | None = Field(
        description="When the line reaches the target; null with `insufficient_data` or without a "
        "line (fewer than 2 points), when the line is flat or points away from the target, when it "
        "is so nearly flat that it would reach the target only after 9999-12-31, the last day a "
        "date can name, and once achieved"
    )
    on_track: bool | None = Field(
        description="Whether `projected_value` reaches the target; true when achieved; null "
        "without a target date or with `insufficient_data`"
    )
    points: list[GoalPointOut] = Field(
        description="The series the line was fitted to: the last 28 days, or the 8 complete ISO "
        "weeks before this one (Mondays) for weekly_volume and running_km"
    )
