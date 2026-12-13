"""P9.4, ADR 0043: the typed diff of two program contents (`program_diff.py`).

The fixtures are written by hand in the stored form of a snapshot, and the expected lists in the
form the API sends them. The base has two days and three exercises; each case of
`test_each_kind_of_change` changes one thing and expects exactly one entry.
"""

from decimal import Decimal
from typing import Any

import pytest

from trainsync.modules.training.program_diff import diff, named_exercises
from trainsync.modules.training.program_snapshot import ProgramSnapshot

BENCH = {
    "exercise_id": 20,
    "sets": 3,
    "rep_min": 8,
    "rep_max": 12,
    "rest_seconds": 90,
    "start_weight_kg": 60.0,
    "progression": "double",
}
ROW = {
    "exercise_id": 30,
    "sets": 3,
    "rep_min": 8,
    "rep_max": 12,
    "rest_seconds": 90,
    "start_weight_kg": None,
    "progression": "double",
}
SQUAT = {
    "exercise_id": 1,
    "sets": 5,
    "rep_min": 3,
    "rep_max": 5,
    "rest_seconds": 180,
    "start_weight_kg": 100.0,
    "progression": "double",
}
DB_BENCH = {
    "exercise_id": 22,
    "sets": 4,
    "rep_min": 6,
    "rep_max": 8,
    "rest_seconds": 120,
    "start_weight_kg": 50.0,
    "progression": "double",
}
UPPER = {"name": "Upper A", "weekday": 0, "start_time": "18:00:00", "exercises": [BENCH, ROW]}
LOWER = {"name": "Lower B", "weekday": 3, "start_time": None, "exercises": [SQUAT]}
FULL = {"name": "Full", "weekday": None, "start_time": None, "exercises": [ROW, SQUAT]}
BASE: dict[str, Any] = {
    "format": 1,
    "name": "Upper/Lower",
    "goal": "hypertrophy",
    "weeks": 8,
    "days": [UPPER, LOWER],
}


def upper(*exercises: dict[str, Any]) -> dict[str, Any]:
    """The base with day 0's exercises replaced."""
    return {**BASE, "days": [{**UPPER, "exercises": list(exercises)}, LOWER]}


def lower(*exercises: dict[str, Any]) -> dict[str, Any]:
    """The base with day 1's exercises replaced."""
    return {**BASE, "days": [UPPER, {**LOWER, "exercises": list(exercises)}]}


def changes(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
    entries = diff(ProgramSnapshot.model_validate(before), ProgramSnapshot.model_validate(after))
    return [entry.model_dump(mode="json") for entry in entries]


def ex(exercise_id: int, sets: int = 3) -> dict[str, Any]:
    return {**ROW, "exercise_id": exercise_id, "sets": sets}


@pytest.mark.parametrize(
    ("after", "expected"),
    [
        pytest.param(
            {**BASE, "name": "Upper/Lower, heavy"},
            [{"type": "program_renamed", "before": "Upper/Lower", "after": "Upper/Lower, heavy"}],
            id="program_renamed",
        ),
        pytest.param(
            {**BASE, "goal": "strength"},
            [{"type": "goal_changed", "before": "hypertrophy", "after": "strength"}],
            id="goal_changed",
        ),
        pytest.param(
            {**BASE, "weeks": 12},
            [{"type": "weeks_changed", "before": 8, "after": 12}],
            id="weeks_changed",
        ),
        pytest.param(
            {**BASE, "days": [UPPER, LOWER, FULL]},
            [{"type": "day_added", "day_index": 2, "day": FULL}],
            id="day_added",
        ),
        pytest.param(
            {**BASE, "days": [UPPER]},
            [{"type": "day_removed", "day_index": 1, "day": LOWER}],
            id="day_removed",
        ),
        pytest.param(
            {**BASE, "days": [{**UPPER, "name": "Push"}, LOWER]},
            [{"type": "day_renamed", "day_index": 0, "before": "Upper A", "after": "Push"}],
            id="day_renamed",
        ),
        pytest.param(
            {**BASE, "days": [UPPER, {**LOWER, "weekday": 4, "start_time": "07:30:00"}]},
            [
                {
                    "type": "day_rescheduled",
                    "day_index": 1,
                    "before": {"weekday": 3, "start_time": None},
                    "after": {"weekday": 4, "start_time": "07:30:00"},
                }
            ],
            id="day_rescheduled",
        ),
        pytest.param(  # the start time alone (P9.4's QA finding 3, closed in P9.17)
            {**BASE, "days": [{**UPPER, "start_time": "19:15:00"}, LOWER]},
            [
                {
                    "type": "day_rescheduled",
                    "day_index": 0,
                    "before": {"weekday": 0, "start_time": "18:00:00"},
                    "after": {"weekday": 0, "start_time": "19:15:00"},
                }
            ],
            id="day_rescheduled_by_time",
        ),
        pytest.param(
            lower(SQUAT, ROW),
            [{"type": "exercise_added", "day_index": 1, "position": 1, "exercise": ROW}],
            id="exercise_added",
        ),
        pytest.param(
            upper(ROW),
            [{"type": "exercise_removed", "day_index": 0, "position": 0, "exercise": BENCH}],
            id="exercise_removed",
        ),
        pytest.param(
            upper(DB_BENCH, ROW),
            [
                {
                    "type": "exercise_swapped",
                    "day_index": 0,
                    "position": 0,
                    "before": BENCH,
                    "after": DB_BENCH,
                }
            ],
            id="exercise_swapped",
        ),
        pytest.param(
            upper(ROW, BENCH),
            [
                {
                    "type": "exercises_reordered",
                    "day_index": 0,
                    "before": [20, 30],
                    "after": [30, 20],
                }
            ],
            id="exercises_reordered",
        ),
        pytest.param(
            upper(BENCH, {**ROW, "sets": 4}),
            [
                {
                    "type": "sets_changed",
                    "day_index": 0,
                    "position": 1,
                    "exercise_id": 30,
                    "before": 3,
                    "after": 4,
                }
            ],
            id="sets_changed",
        ),
        pytest.param(
            upper({**BENCH, "rep_min": 6}, ROW),
            [
                {
                    "type": "reps_changed",
                    "day_index": 0,
                    "position": 0,
                    "exercise_id": 20,
                    "before": {"rep_min": 8, "rep_max": 12},
                    "after": {"rep_min": 6, "rep_max": 12},
                }
            ],
            id="reps_changed",
        ),
        pytest.param(
            lower({**SQUAT, "rest_seconds": 240}),
            [
                {
                    "type": "rest_changed",
                    "day_index": 1,
                    "position": 0,
                    "exercise_id": 1,
                    "before": 180,
                    "after": 240,
                }
            ],
            id="rest_changed",
        ),
        pytest.param(
            lower({**SQUAT, "start_weight_kg": 90.0}),
            [
                {
                    "type": "weight_changed",
                    "day_index": 1,
                    "position": 0,
                    "exercise_id": 1,
                    "before": 100.0,
                    "after": 90.0,
                }
            ],
            id="weight_changed",
        ),
        pytest.param(
            upper({**BENCH, "progression": "none"}, ROW),
            [
                {
                    "type": "progression_changed",
                    "day_index": 0,
                    "position": 0,
                    "exercise_id": 20,
                    "before": "double",
                    "after": "none",
                }
            ],
            id="progression_changed",
        ),
    ],
)
def test_each_kind_of_change(after: dict[str, Any], expected: list[dict[str, Any]]) -> None:
    assert changes(BASE, after) == expected


def test_equal_snapshots_have_no_changes() -> None:
    assert changes(BASE, BASE) == []
    # A weight's form is no change: 100 and 100.00 are the same weight.
    one = ProgramSnapshot.model_validate(BASE)
    heavy = one.days[1].exercises[0].model_copy(update={"start_weight_kg": Decimal("100.00")})
    other = one.model_copy(
        update={"days": (one.days[0], one.days[1].model_copy(update={"exercises": (heavy,)}))}
    )
    assert other.days[1].exercises[0].start_weight_kg == Decimal("100.00")
    assert diff(one, other) == []


def test_a_removal_moves_no_other_exercise() -> None:
    assert changes(upper(BENCH, ROW, SQUAT), upper(BENCH, SQUAT)) == [
        {"type": "exercise_removed", "day_index": 0, "position": 1, "exercise": ROW}
    ]


def test_a_swap_carries_its_new_dose() -> None:
    # Every field of the new exercise differs from the old one's: one entry, nothing beside it.
    swapped_in = {**DB_BENCH, "progression": "none"}
    assert changes(BASE, upper(swapped_in, ROW)) == [
        {
            "type": "exercise_swapped",
            "day_index": 0,
            "position": 0,
            "before": BENCH,
            "after": swapped_in,
        }
    ]


def test_repeated_exercises_pair_by_occurrence() -> None:
    # The first bench of each side pairs with the first, the second with the second.
    assert changes(upper(ex(20, 3), ex(20, 5)), upper(ex(20, 4), ex(20, 5))) == [
        {
            "type": "sets_changed",
            "day_index": 0,
            "position": 0,
            "exercise_id": 20,
            "before": 3,
            "after": 4,
        }
    ]


def test_unpaired_exercises_pair_as_swaps_in_order_of_place() -> None:
    a, b, c, d, e = ex(1), ex(2), ex(3), ex(4), ex(5)
    assert changes(upper(a, b, c), upper(a, d, c, e)) == [
        {"type": "exercise_swapped", "day_index": 0, "position": 1, "before": b, "after": d},
        {"type": "exercise_added", "day_index": 0, "position": 3, "exercise": e},
    ]


def test_the_order_of_the_list() -> None:
    curl, lunge, calf, dip, hip_thrust = ex(40), ex(50), ex(60), ex(70), ex(80)
    before = {
        **BASE,
        "days": [
            {**UPPER, "exercises": [BENCH, ROW, curl]},
            {**LOWER, "exercises": [SQUAT, lunge, calf]},
        ],
    }
    after = {
        "format": 1,
        "name": "Upper/Lower, heavy",
        "goal": "strength",
        "weeks": 12,
        "days": [
            {
                "name": "Push",
                "weekday": 1,
                "start_time": "18:00:00",
                "exercises": [
                    {**ROW, "sets": 4, "start_weight_kg": 40.0},
                    {**BENCH, "rest_seconds": 120},
                    DB_BENCH,
                    dip,
                ],
            },
            {
                **LOWER,
                "name": "Legs",
                "exercises": [{**SQUAT, "rep_max": 6, "progression": "none"}, hip_thrust],
            },
            FULL,
        ],
    }
    assert changes(before, after) == [
        {"type": "program_renamed", "before": "Upper/Lower", "after": "Upper/Lower, heavy"},
        {"type": "goal_changed", "before": "hypertrophy", "after": "strength"},
        {"type": "weeks_changed", "before": 8, "after": 12},
        {"type": "day_renamed", "day_index": 0, "before": "Upper A", "after": "Push"},
        {
            "type": "day_rescheduled",
            "day_index": 0,
            "before": {"weekday": 0, "start_time": "18:00:00"},
            "after": {"weekday": 1, "start_time": "18:00:00"},
        },
        {
            "type": "exercise_swapped",
            "day_index": 0,
            "position": 2,
            "before": curl,
            "after": DB_BENCH,
        },
        {"type": "exercise_added", "day_index": 0, "position": 3, "exercise": dip},
        {"type": "exercises_reordered", "day_index": 0, "before": [20, 30], "after": [30, 20]},
        {
            "type": "sets_changed",
            "day_index": 0,
            "position": 0,
            "exercise_id": 30,
            "before": 3,
            "after": 4,
        },
        {
            "type": "weight_changed",
            "day_index": 0,
            "position": 0,
            "exercise_id": 30,
            "before": None,
            "after": 40.0,
        },
        {
            "type": "rest_changed",
            "day_index": 0,
            "position": 1,
            "exercise_id": 20,
            "before": 90,
            "after": 120,
        },
        {"type": "day_renamed", "day_index": 1, "before": "Lower B", "after": "Legs"},
        {"type": "exercise_removed", "day_index": 1, "position": 2, "exercise": calf},
        {
            "type": "exercise_swapped",
            "day_index": 1,
            "position": 1,
            "before": lunge,
            "after": hip_thrust,
        },
        {
            "type": "reps_changed",
            "day_index": 1,
            "position": 0,
            "exercise_id": 1,
            "before": {"rep_min": 3, "rep_max": 5},
            "after": {"rep_min": 3, "rep_max": 6},
        },
        {
            "type": "progression_changed",
            "day_index": 1,
            "position": 0,
            "exercise_id": 1,
            "before": "double",
            "after": "none",
        },
        {"type": "day_added", "day_index": 2, "day": FULL},
    ]


def test_named_exercises_are_those_of_both_sides() -> None:
    before = {**BASE, "days": [UPPER, LOWER, {**FULL, "exercises": [ex(40)]}]}
    after = {**BASE, "days": [{**UPPER, "exercises": [DB_BENCH, {**ROW, "sets": 4}]}]}
    entries = diff(ProgramSnapshot.model_validate(before), ProgramSnapshot.model_validate(after))
    # The swap's two sides, the changed row, and every exercise of the two removed days.
    assert named_exercises(entries) == [1, 20, 22, 30, 40]
    assert named_exercises([]) == []
