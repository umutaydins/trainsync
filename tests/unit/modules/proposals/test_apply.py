"""P9.5, ADR 0045: applying typed changes to a program's content (`proposals/apply.py`).

The contents are written by hand in the stored form of a snapshot. Applying the whole diff of two
contents to the first gives the second; a part of a diff whose changes keep every exercise at its
place applies alone, and the diff of its result is exactly that part.
"""

from itertools import combinations
from typing import Any

import pytest

from trainsync.modules.proposals.apply import NotApplicableError, apply
from trainsync.modules.training.program_diff import DayAdded, DiffEntry, SetsChanged, diff
from trainsync.modules.training.program_snapshot import ProgramSnapshot, SnapshotDay


def ex(exercise_id: int, sets: int = 3, **dose: Any) -> dict[str, Any]:
    return {
        "exercise_id": exercise_id,
        "sets": sets,
        "rep_min": 8,
        "rep_max": 12,
        "rest_seconds": 90,
        "start_weight_kg": 60.0,
        "progression": "double",
        **dose,
    }


BENCH, ROW, CURL, SQUAT, DIP = ex(20), ex(30), ex(40), ex(1), ex(70)
UPPER = {"name": "Upper", "weekday": 0, "start_time": "18:00:00", "exercises": [BENCH, ROW, CURL]}
LOWER = {"name": "Lower", "weekday": 3, "start_time": None, "exercises": [SQUAT]}
ARMS = {"name": "Arms", "weekday": None, "start_time": "07:30:00", "exercises": [CURL, DIP]}
BASE: dict[str, Any] = {
    "format": 1,
    "name": "Upper/Lower",
    "goal": "hypertrophy",
    "weeks": 8,
    "days": [UPPER, LOWER],
}


def content(raw: dict[str, Any]) -> ProgramSnapshot:
    return ProgramSnapshot.model_validate(raw)


def upper(*exercises: dict[str, Any]) -> dict[str, Any]:
    """The base with day 0's exercises replaced."""
    return {**BASE, "days": [{**UPPER, "exercises": list(exercises)}, LOWER]}


def days(*days: dict[str, Any]) -> dict[str, Any]:
    return {**BASE, "days": list(days)}


# Two contents and the kinds their diff holds, in its order.
INVERTED = {
    "program_renamed": (BASE, {**BASE, "name": "Heavy"}, ["program_renamed"]),
    "goal_changed": (BASE, {**BASE, "goal": "strength"}, ["goal_changed"]),
    "weeks_changed": (BASE, {**BASE, "weeks": 12}, ["weeks_changed"]),
    "day_added": (BASE, days(UPPER, LOWER, ARMS, UPPER), ["day_added", "day_added"]),
    "day_removed": (days(UPPER, LOWER, ARMS), days(UPPER), ["day_removed", "day_removed"]),
    "day_renamed": (BASE, days(UPPER, {**LOWER, "name": "Legs"}), ["day_renamed"]),
    "day_rescheduled": (
        BASE,
        days(UPPER, {**LOWER, "weekday": 4, "start_time": "07:30:00"}),
        ["day_rescheduled"],
    ),
    "exercise_added": (BASE, upper(BENCH, DIP, ROW, CURL), ["exercise_added"]),
    "exercise_removed": (BASE, upper(BENCH, CURL), ["exercise_removed"]),
    "exercise_swapped": (BASE, upper(BENCH, ex(70, 5), CURL), ["exercise_swapped"]),
    "exercises_reordered": (BASE, upper(CURL, BENCH, ROW), ["exercises_reordered"]),
    "sets_changed": (BASE, upper(BENCH, ex(30, 4), CURL), ["sets_changed"]),
    "reps_changed": (
        BASE,
        upper(BENCH, ex(30, rep_min=10, rep_max=15), CURL),
        ["reps_changed"],
    ),
    "rest_changed": (BASE, upper(BENCH, ex(30, rest_seconds=120), CURL), ["rest_changed"]),
    "weight_changed": (BASE, upper(BENCH, ex(30, start_weight_kg=72.5), CURL), ["weight_changed"]),
    "progression_changed": (
        BASE,
        upper(BENCH, ex(30, progression="none"), CURL),
        ["progression_changed"],
    ),
    # An exercise planned twice in a day: the one left out is its last occurrence.
    "one of two removed": (
        upper(ex(20, 3), ROW, ex(20, 5)),
        upper(ex(20, 3), ROW),
        ["exercise_removed"],
    ),
    "one of two swapped": (
        upper(ex(20, 3), ROW, ex(20, 5)),
        upper(DIP, ex(20, 3), ROW),
        ["exercise_swapped"],
    ),
    "two of one exercise reordered": (
        upper(ex(20, 3), ROW, ex(20, 5), CURL),
        upper(ROW, ex(20, 3), CURL, ex(20, 5)),
        ["exercises_reordered"],
    ),
    # Every kind of a kept day at once: a removal, a swap, a reorder, a dose of a moved exercise.
    "a day made over": (
        upper(BENCH, ROW, CURL, SQUAT, ex(50)),
        upper(CURL, DIP, ex(20, 4, rest_seconds=60)),
        [
            "exercise_removed",
            "exercise_removed",
            "exercise_swapped",
            "exercises_reordered",
            "sets_changed",
            "rest_changed",
        ],
    ),
}


@pytest.mark.parametrize("case", list(INVERTED))
def test_apply_inverts_a_complete_diff(case: str) -> None:
    before, after, kinds = INVERTED[case]
    changes = diff(content(before), content(after))
    assert [entry.type for entry in changes] == kinds
    assert apply(content(before), changes) == content(after)


def test_no_change_gives_the_same_content() -> None:
    assert apply(content(BASE), []) == content(BASE)


def test_apply_of_position_stable_subsets() -> None:
    """The kinds that move nothing: every part of such a diff, applied alone, is exactly itself."""
    after = {
        **BASE,
        "name": "Heavy",
        "goal": "strength",
        "days": [
            {**UPPER, "exercises": [ex(20, 4, rep_min=5, rep_max=5), DIP, CURL]},
            {**LOWER, "name": "Legs", "exercises": [ex(1, rest_seconds=180, start_weight_kg=90)]},
        ],
    }
    whole = diff(content(BASE), content(after))
    assert [entry.type for entry in whole] == [
        "program_renamed",
        "goal_changed",
        "exercise_swapped",
        "sets_changed",
        "reps_changed",
        "day_renamed",
        "rest_changed",
        "weight_changed",
    ]
    parts = [list(p) for n in range(1, len(whole) + 1) for p in combinations(whole, n)]
    assert len(parts) == 255
    for part in parts:
        assert diff(content(BASE), apply(content(BASE), part)) == part


def sets(day_index: int, position: int) -> SetsChanged:
    return SetsChanged(
        type="sets_changed",
        day_index=day_index,
        position=position,
        exercise_id=20,
        before=3,
        after=4,
    )


def entry(before: dict[str, Any], after: dict[str, Any], kind: str) -> DiffEntry:
    """The one entry of this kind in the diff of the two."""
    (found,) = [e for e in diff(content(before), content(after)) if e.type == kind]
    return found


# Changes that do not fit the base: each names a place, or an exercise, that is not there.
MISFITS: dict[str, list[DiffEntry]] = {
    "a day that is not there": [sets(2, 0)],
    "a place that is not there": [sets(0, 3)],
    # Base of four exercises, so its fifth place is past the end of the base's three and one.
    "an addition past the end": [
        entry(upper(BENCH, ROW, CURL, SQUAT), upper(BENCH, ROW, CURL, SQUAT, DIP), "exercise_added")
    ],
    "an order of other exercises": [
        entry(upper(BENCH, DIP), upper(DIP, BENCH), "exercises_reordered")
    ],
    "a removal of an exercise the day lacks": [
        entry(upper(BENCH, DIP), upper(BENCH), "exercise_removed")
    ],
    "a removal of a day that is not there": [
        entry(days(UPPER, LOWER, ARMS), days(UPPER, LOWER), "day_removed")
    ],
    "two exercises at one place": [
        entry(upper(BENCH), upper(DIP, BENCH), "exercise_added"),
        entry(upper(BENCH), upper(SQUAT, BENCH), "exercise_added"),
    ],
    "a day added away from the end": [
        DayAdded(type="day_added", day_index=3, day=SnapshotDay.model_validate(ARMS))
    ],
}


@pytest.mark.parametrize("case", list(MISFITS))
def test_changes_that_do_not_fit_are_refused(case: str) -> None:
    with pytest.raises(NotApplicableError):
        apply(content(BASE), MISFITS[case])
