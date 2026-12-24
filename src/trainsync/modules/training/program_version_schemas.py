"""Schemas of a program's versions: the list, the diff and the revert (P9.4, ADR 0043)."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from trainsync.modules.training.models import MAX_REASON_LENGTH, ChangeSource, ProgramVersion
from trainsync.modules.training.program_diff import DiffEntry
from trainsync.modules.training.program_snapshot import SNAPSHOT_EXERCISE_EXAMPLE
from trainsync.modules.training.schemas import EXERCISE_EXAMPLE, ExerciseOut

REVERT_REASON_EXAMPLE = "Back to the heavier start"
VERSION_EXAMPLE: dict[str, Any] = {
    "version": 4,
    "change_source": "user",
    "reason": REVERT_REASON_EXAMPLE,
    "restored_version": 2,
    "created_at": "2026-12-12T09:30:00Z",
}
VERSION_PAGE_EXAMPLE: dict[str, Any] = {
    "program_id": 3,
    "current_version": 4,
    "items": [
        VERSION_EXAMPLE,
        {
            "version": 3,
            "change_source": "engine",
            "reason": "stalled_lift",
            "created_at": "2026-12-06T19:00:00Z",
        },
    ],
    "next_before": 3,
}
REVERT_IN_EXAMPLE: dict[str, Any] = {"version": 2, "reason": REVERT_REASON_EXAMPLE}
DIFF_EXAMPLE: dict[str, Any] = {
    "program_id": 3,
    "from_version": 2,
    "to_version": 3,
    "changes": [
        {
            "type": "exercise_swapped",
            "day_index": 0,
            "position": 0,
            "before": SNAPSHOT_EXERCISE_EXAMPLE,
            "after": {
                **SNAPSHOT_EXERCISE_EXAMPLE,
                "exercise_id": 22,
                "sets": 4,
                "rep_min": 6,
                "rep_max": 8,
                "rest_seconds": 120,
                "start_weight_kg": 50.0,
            },
        },
        {
            "type": "weight_changed",
            "day_index": 1,
            "position": 0,
            "exercise_id": 1,
            "before": 100.0,
            "after": 90.0,
        },
    ],
    "exercises": [
        {
            **EXERCISE_EXAMPLE,
            "id": 1,
            "slug": "back-squat",
            "name": "Back Squat",
            "primary_muscle": "quads",
            "secondary_muscles": ["glutes", "hamstrings", "core"],
            "movement_pattern": "squat",
        },
        EXERCISE_EXAMPLE,
        {
            **EXERCISE_EXAMPLE,
            "id": 22,
            "slug": "dumbbell-bench-press",
            "name": "Dumbbell Bench Press",
            "equipment": "dumbbell",
        },
    ],
}


class ProgramVersionOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [VERSION_EXAMPLE]})

    version: int = Field(description="Its number: 1 for the program as created, then one up")
    change_source: ChangeSource = Field(
        description=(
            "Who made it: `user` (created, edited or reverted the program), `engine` (a "
            "proposal of the weekly review, approved or applied as minor; `reason` then holds "
            "the ids of its rules, ADR 0045) or `llm` (a draft of the language model that you "
            "asked for and approved; `reason` is then `llm_draft`, ADR 0047)"
        )
    )
    reason: str | None = Field(default=None, description="Why, as given with the change")
    restored_version: int | None = Field(
        default=None, description="A revert: the version whose content it restored"
    )
    created_at: datetime

    @classmethod
    def from_row(cls, row: ProgramVersion) -> "ProgramVersionOut":
        return cls(
            version=row.version,
            change_source=ChangeSource(row.change_source),
            reason=row.reason,
            restored_version=row.restored_version,
            created_at=row.created_at,
        )


class ProgramVersionPage(BaseModel):
    """One page of a program's versions, newest first."""

    model_config = ConfigDict(json_schema_extra={"examples": [VERSION_PAGE_EXAMPLE]})

    program_id: int
    current_version: int = Field(description="The program's version now, the newest")
    items: list[ProgramVersionOut]
    next_before: int | None = Field(
        description="Pass as `before` for the next page; null on the last page"
    )


class RevertIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [REVERT_IN_EXAMPLE]})

    version: int = Field(ge=1, description="The version whose content becomes the program's")
    reason: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_REASON_LENGTH,
        description="Why; stored with the new version",
    )


class ProgramDiffOut(BaseModel):
    """`before` in an entry is version `from_version`'s value, `after` version `to_version`'s."""

    model_config = ConfigDict(json_schema_extra={"examples": [DIFF_EXAMPLE]})

    program_id: int
    from_version: int
    to_version: int
    changes: list[DiffEntry] = Field(
        description="What changed, in order: the program, then each day by place (ADR 0043)"
    )
    exercises: list[ExerciseOut] = Field(
        description="Every exercise the changes name, by id, so they can be shown by name"
    )
