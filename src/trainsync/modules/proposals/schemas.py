"""Requests and answers of `/v1/proposals` (P9.5, ADR 0045; nutrition proposals: ADR 0046)."""

from collections.abc import Mapping
from datetime import date, datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from trainsync.modules.proposals.changes import (
    OVERPERFORMANCE_EXAMPLE,
    SETS_CHANGE_EXAMPLE,
    STALLED_LIFT_EXAMPLE,
    Minor,
    Reason,
    ReasonPlace,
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
from trainsync.modules.proposals.nutrition.changes import (
    ENERGY_REASON_EXAMPLE,
    KCAL_CHANGE_EXAMPLE,
    PROTEIN_CHANGE_EXAMPLE,
    PROTEIN_REASON_EXAMPLE,
    NutritionReason,
    TargetChange,
)
from trainsync.modules.training.program_diff import DiffEntry, named_exercises
from trainsync.modules.training.schemas import EXERCISE_EXAMPLE, ExerciseOut

MAX_SELECTED = 1000

# What an answer shows, of a proposal of either kind. The code that works on one kind reads that
# kind's own types.
AnyChange = Annotated[DiffEntry | TargetChange, Field(discriminator="type")]
AnyReason = Annotated[Reason | NutritionReason, Field(discriminator="rule")]
_REASONS: TypeAdapter[list[AnyReason]] = TypeAdapter(list[AnyReason])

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
ROW_EXAMPLE: dict[str, Any] = {
    **EXERCISE_EXAMPLE,
    "id": 32,
    "slug": "barbell-row",
    "name": "Barbell Row",
    "primary_muscle": "back",
    "secondary_muscles": ["biceps", "forearms"],
    "movement_pattern": "horizontal_pull",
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
    "exercises": [ROW_EXAMPLE],
}
# Toward 75 kg: 2250 kcal instead of 2400 and 130 g of protein instead of 120. The numbers are
# worked out in `nutrition/changes.py`.
NUTRITION_EXAMPLE: dict[str, Any] = {
    "id": 13,
    "kind": "nutrition",
    "source": "rules",
    "status": "pending",
    "review_date": "2026-12-13",
    "created_at": "2026-12-13T17:37:06Z",
    "stale": False,
    "changes": [
        {
            "index": 0,
            "change": KCAL_CHANGE_EXAMPLE,
            "reason": 0,
            "minor": False,
            "applied": False,
        },
        {
            "index": 1,
            "change": PROTEIN_CHANGE_EXAMPLE,
            "reason": 1,
            "minor": False,
            "applied": False,
        },
    ],
    "reasons": [ENERGY_REASON_EXAMPLE, PROTEIN_REASON_EXAMPLE],
    "exercises": [],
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


class ProposedChangeOut(BaseModel):
    model_config = ConfigDict(frozen=True, json_schema_extra={"examples": [CHANGE_EXAMPLE]})

    change: AnyChange = Field(
        description="For `kind` `program` in the form of a program's diff (ADR 0043); for "
        "`nutrition` a target of the nutrition profile, `kcal_target_changed` or "
        "`protein_target_changed` (ADR 0046)"
    )
    reason: ReasonPlace
    minor: Minor
    index: int = Field(description="Its place in `changes`: what an approval names it by")
    applied: bool = Field(
        description="It went into the version `applied_version`, or for `nutrition` into the "
        "nutrition profile; false while nothing is applied, and for a change an approval left out"
    )


class ProposalOut(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={"examples": [PENDING_EXAMPLE, APPROVED_EXAMPLE, NUTRITION_EXAMPLE]}
    )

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
        "later Sunday was reviewed, or for `source` `llm` when a weekly review proposed or applied "
        "changes to its program; `applied`: minor changes applied without asking "
        "(`auto_apply_minor`), never for `source` `llm`"
    )
    review_date: date = Field(
        description="The Sunday whose review made it, for `source` `llm` the day you asked for "
        "it; in your time zone"
    )
    created_at: datetime
    decided_at: datetime | None = Field(
        default=None, description="When it left `pending`; null while it is"
    )
    applied_version: int | None = Field(
        default=None,
        description="The program's version that its approval wrote, or the review itself when it "
        "applied the changes; null while nothing is applied, and always for `nutrition`: its "
        "approval writes the targets into the nutrition profile, which has no versions",
    )
    note: str | None = Field(default=None, description="Your note on a rejection")
    stale: bool = Field(
        description="Pending, but what it was computed from has changed since, so it can only be "
        "rejected: the program; for `nutrition` a target it replaces, the weight goal, or the data "
        "of the nutrition profile that its reasons rest on; also, for `nutrition`, once eight days "
        "have passed since `review_date`"
    )
    changes: list[ProposedChangeOut] = Field(
        description="What it changes: in the order of a program's diff (ADR 0043), or the calories "
        "before the protein"
    )
    reasons: list[AnyReason] = Field(
        description="Why: a rule's id with the numbers it saw; for `source` `llm` one `llm_draft` "
        "for each place of the program the draft changes"
    )
    exercises: list[ExerciseOut] = Field(
        description="Every exercise the changes and the reasons name, by id, so they can be shown "
        "by name"
    )

    @classmethod
    def from_row(
        cls, row: Proposal, exercises: Mapping[int, ExerciseOut], *, stale: bool
    ) -> "ProposalOut":
        """`exercises` holds at least every exercise `exercises_named` gives for the row."""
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
            stale=stale,
            changes=[
                ProposedChangeOut.model_validate({**stored, "index": i, "applied": i in applied})
                for i, stored in enumerate(row.payload)
            ],
            reasons=_REASONS.validate_python(row.reasons),
            exercises=[exercises[i] for i in exercises_named(row) if i in exercises],
        )


def exercises_named(row: Proposal) -> list[int]:
    """The ids of every exercise the proposal's changes and reasons name, in order; a nutrition
    proposal names none."""
    if row.kind == ProposalKind.NUTRITION:
        return []
    in_changes = named_exercises([c.change for c in stored_changes(row.payload)])
    return sorted({*in_changes, *exercises_of_reasons(stored_reasons(row.reasons))})


class ProposalPage(BaseModel):
    """One page of the caller's proposals, newest first."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "items": [NUTRITION_EXAMPLE, PENDING_EXAMPLE, APPROVED_EXAMPLE],
                    "next_before": 11,
                    "llm_enabled": False,
                }
            ]
        }
    )

    items: list[ProposalOut]
    next_before: int | None = Field(
        description="Pass as `before` for the next page; null on the last page"
    )
    # A factory, not a default: a default makes the field required in the web's types, and older
    # web code does not have it.
    llm_enabled: bool = Field(
        default_factory=bool,
        description="Whether this server answers `POST /v1/proposals/draft` and "
        "`POST /v1/proposals/{proposal_id}/explanation`; while false both answer `llm_disabled`",
    )
