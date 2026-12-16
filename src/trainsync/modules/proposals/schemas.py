"""Requests and answers of `/v1/proposals` (P9.5, ADR 0045)."""

from collections.abc import Mapping
from datetime import date, datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from trainsync.modules.proposals.changes import (
    OVERPERFORMANCE_EXAMPLE,
    SETS_CHANGE_EXAMPLE,
    STALLED_LIFT_EXAMPLE,
    ProposedChange,
    Reason,
    exercises_of_reasons,
    stored_changes,
    stored_reasons,
)
from trainsync.modules.proposals.models import (
    MAX_NOTE_LENGTH,
    Proposal,
    ProposalKind,
    ProposalSource,
    ProposalStatus,
)
from trainsync.modules.training.program_diff import named_exercises
from trainsync.modules.training.schemas import EXERCISE_EXAMPLE, ExerciseOut

MAX_SELECTED = 1000

CHANGE_EXAMPLE: dict[str, Any] = {
    "index": 0,
    "change": SETS_CHANGE_EXAMPLE,
    "reason": 0,
    "minor": False,
    "applied": False,
}
# Bench press, 5 x 5 at 80 kg three times without a gain: 4 x 8 at 72.5 kg.
PENDING_EXAMPLE: dict[str, Any] = {
    "id": 12,
    "kind": "program",
    "program_id": 3,
    "base_version": 4,
    "source": "rules",
    "status": "pending",
    "review_date": "2026-12-13",
    "created_at": "2026-12-13T17:37:05Z",
    "stale": False,
    "changes": [
        CHANGE_EXAMPLE,
        {
            "index": 1,
            "change": {
                "type": "reps_changed",
                "day_index": 0,
                "position": 0,
                "exercise_id": 20,
                "before": {"rep_min": 5, "rep_max": 5},
                "after": {"rep_min": 8, "rep_max": 8},
            },
            "reason": 0,
            "minor": False,
            "applied": False,
        },
        {
            "index": 2,
            "change": {
                "type": "weight_changed",
                "day_index": 0,
                "position": 0,
                "exercise_id": 20,
                "before": 60.0,
                "after": 72.5,
            },
            "reason": 0,
            "minor": False,
            "applied": False,
        },
    ],
    "reasons": [STALLED_LIFT_EXAMPLE],
    "exercises": [EXERCISE_EXAMPLE],
}
# Barbell row, 12 reps and more on a maximum of 10, twice: 105 kg instead of 100, as version 4.
APPROVED_EXAMPLE: dict[str, Any] = {
    "id": 11,
    "kind": "program",
    "program_id": 3,
    "base_version": 3,
    "source": "rules",
    "status": "approved",
    "review_date": "2026-12-06",
    "created_at": "2026-12-06T17:37:04Z",
    "decided_at": "2026-12-06T18:02:40Z",
    "applied_version": 4,
    "stale": False,
    "changes": [
        {
            "index": 0,
            "change": {
                "type": "weight_changed",
                "day_index": 0,
                "position": 1,
                "exercise_id": 32,
                "before": 80.0,
                "after": 105.0,
            },
            "reason": 0,
            "minor": True,
            "applied": True,
        }
    ],
    "reasons": [OVERPERFORMANCE_EXAMPLE],
    "exercises": [
        {
            **EXERCISE_EXAMPLE,
            "id": 32,
            "slug": "barbell-row",
            "name": "Barbell Row",
            "primary_muscle": "back",
            "secondary_muscles": ["biceps", "forearms"],
            "movement_pattern": "horizontal_pull",
        }
    ],
}


REJECT_EXAMPLE: dict[str, Any] = {"note": "Not this week"}


class ApproveIn(BaseModel):
    # A misspelt `changes` is refused: ignored, it would approve every change.
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"changes": [0, 2]}]})

    changes: list[Annotated[int, Field(ge=0)]] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_SELECTED,
        description="The `index` of each change to apply, none twice; null or left out: all of "
        "them. The changes of a reason with `atomic` go together",
    )

    @field_validator("changes")
    @classmethod
    def _distinct(cls, value: list[int] | None) -> list[int] | None:
        if value is not None and len(set(value)) != len(value):
            raise ValueError("name each change once")
        return value


class RejectIn(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [REJECT_EXAMPLE]})

    note: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_NOTE_LENGTH,
        description="Why, in your words; kept with the proposal",
    )


class ProposedChangeOut(ProposedChange):
    model_config = ConfigDict(frozen=True, json_schema_extra={"examples": [CHANGE_EXAMPLE]})

    index: int = Field(description="Its place in `changes`: what an approval names it by")
    applied: bool = Field(
        description="It is in the version `applied_version`; false while nothing is applied, and "
        "for a change an approval left out"
    )


class ProposalOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [PENDING_EXAMPLE, APPROVED_EXAMPLE]})

    id: int
    kind: ProposalKind
    program_id: int | None = Field(
        default=None, description="The program it changes; null for another `kind`"
    )
    base_version: int | None = Field(
        default=None, description="The program's version the changes were computed against"
    )
    source: ProposalSource
    status: ProposalStatus = Field(
        description="`pending`; `approved` or `rejected` by you; `expired`: still pending when a "
        "later week was reviewed; `applied`: minor changes applied without asking "
        "(`auto_apply_minor`)"
    )
    review_date: date = Field(description="The Sunday whose review made it, in your time zone")
    created_at: datetime
    decided_at: datetime | None = Field(
        default=None, description="When it left `pending`; null while it is"
    )
    applied_version: int | None = Field(
        default=None,
        description="The program's version that its approval wrote, or the review itself when it "
        "applied the changes; null while nothing is applied",
    )
    note: str | None = Field(default=None, description="Your note on a rejection")
    stale: bool = Field(
        description="Pending, but the program has changed since: it can only be rejected"
    )
    changes: list[ProposedChangeOut] = Field(
        description="What it changes, in the order of a program's diff (ADR 0043)"
    )
    reasons: list[Reason] = Field(description="Why: a rule's id with the numbers it saw")
    exercises: list[ExerciseOut] = Field(
        description="Every exercise the changes and the reasons name, by id, so they can be shown "
        "by name"
    )

    @classmethod
    def from_row(
        cls, row: Proposal, versions: Mapping[int, int], exercises: Mapping[int, ExerciseOut]
    ) -> "ProposalOut":
        """`versions` holds the current version of each program of the user's, `exercises` at
        least every exercise `exercises_named` gives for the row."""
        changes = stored_changes(row.payload)
        applied = set(row.applied_changes or [])
        return cls(
            id=row.id,
            kind=ProposalKind(row.kind),
            program_id=row.program_id,
            base_version=row.base_version,
            source=ProposalSource(row.source),
            status=ProposalStatus(row.status),
            review_date=row.review_date,
            created_at=row.created_at,
            decided_at=row.decided_at,
            applied_version=row.applied_version,
            note=row.note,
            stale=row.status == ProposalStatus.PENDING
            and row.program_id is not None
            and versions.get(row.program_id) != row.base_version,
            changes=[
                ProposedChangeOut(
                    index=i, change=c.change, reason=c.reason, minor=c.minor, applied=i in applied
                )
                for i, c in enumerate(changes)
            ],
            reasons=stored_reasons(row.reasons),
            exercises=[exercises[i] for i in exercises_named(row) if i in exercises],
        )


def exercises_named(row: Proposal) -> list[int]:
    """The ids of every exercise the proposal's changes and reasons name, in order."""
    in_changes = named_exercises([c.change for c in stored_changes(row.payload)])
    return sorted({*in_changes, *exercises_of_reasons(stored_reasons(row.reasons))})


class ProposalPage(BaseModel):
    """One page of the caller's proposals, newest first."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"items": [PENDING_EXAMPLE, APPROVED_EXAMPLE], "next_before": 11}]
        }
    )

    items: list[ProposalOut]
    next_before: int | None = Field(
        description="Pass as `before` for the next page; null on the last page"
    )
