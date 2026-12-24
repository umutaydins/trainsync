"""P9.5 (contract check, B3): the proposal of the largest program the API accepts fits the columns.

`proposals.payload` and `proposals.reasons` are refused above `MAX_JSON_BYTES`, so a review whose
lists are longer would fail every week. PostgreSQL measures the text it stores: a blank after each
comma and colon, characters beyond ASCII as they are, which is how `_stored_bytes` writes it.
"""

import json
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import pytest

from trainsync.modules.proposals.changes import ProposedChange, StalledLiftReason
from trainsync.modules.proposals.models import MAX_JSON_BYTES
from trainsync.modules.training.models import ProgramGoal, Progression
from trainsync.modules.training.program_diff import diff
from trainsync.modules.training.program_schemas import (
    DAYS_PER_WEEK,
    MAX_EXERCISES_PER_DAY,
    ProgramIn,
)
from trainsync.modules.training.program_snapshot import (
    ProgramSnapshot,
    SnapshotDay,
    SnapshotExercise,
)

PLACES = DAYS_PER_WEEK * MAX_EXERCISES_PER_DAY  # 140
# Long numbers on both sides: ids of a large library, weights with two decimals.
FIRST_ID = 1_000_000
HYPERTROPHY = (10, 10, 12, 100, "497.25")
STALLED = (9, 13, 15, 100, "472.25")
STRENGTH = (9, 10, 11, 180, "497.25")


def _largest(goal: ProgramGoal, dose: tuple[int, int, int, int, str]) -> ProgramSnapshot:
    sets, rep_min, rep_max, rest, kg = dose
    made = ProgramSnapshot(
        format=1,
        name="P" * 80,
        goal=goal,
        weeks=52,
        days=tuple(
            SnapshotDay(
                name="D" * 80,
                weekday=None,
                start_time=None,
                exercises=tuple(
                    SnapshotExercise(
                        exercise_id=FIRST_ID + place,
                        sets=sets,
                        rep_min=rep_min,
                        rep_max=rep_max,
                        rest_seconds=rest,
                        start_weight_kg=Decimal(kg),
                        progression=Progression.DOUBLE,
                    )
                    for place in range(MAX_EXERCISES_PER_DAY)
                ),
            )
            for _ in range(DAYS_PER_WEEK)
        ),
    )
    ProgramIn.model_validate(made.model_dump())  # the API takes it
    return made


def _stored_bytes(items: Sequence[Any]) -> int:
    stored = [item.model_dump(mode="json") for item in items]
    return len(json.dumps(stored, ensure_ascii=False).encode())


@pytest.mark.parametrize(
    ("after", "entries"),
    [
        # Every lift stalled: one set less, another rep range and the weight for it, each.
        pytest.param(_largest(ProgramGoal.HYPERTROPHY, STALLED), 3 * PLACES, id="stalled lifts"),
        # The goal, then the sets, the reps and the rest of every exercise.
        pytest.param(
            _largest(ProgramGoal.STRENGTH, STRENGTH), 3 * PLACES + 1, id="template switch"
        ),
    ],
)
def test_the_changes_of_the_largest_program_fit(after: ProgramSnapshot, entries: int) -> None:
    changes = diff(_largest(ProgramGoal.HYPERTROPHY, HYPERTROPHY), after)
    assert len(changes) == entries
    payload = [ProposedChange(change=c, reason=PLACES - 1, minor=False) for c in changes]
    assert _stored_bytes(payload) <= MAX_JSON_BYTES


def test_the_reasons_of_the_largest_program_fit() -> None:
    """A reason per place, each with three sessions of ten sets."""
    reason = StalledLiftReason(
        rule="stalled_lift",
        atomic=False,
        exercise_id=FIRST_ID,
        weight_kg=Decimal("497.25"),
        reps=((12,) * 10,) * 3,
        action="reps",
        to_kg=Decimal("472.25"),
    )
    assert _stored_bytes([reason] * PLACES) <= MAX_JSON_BYTES
