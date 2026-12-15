"""P9.5, ADR 0045: which changes are minor (`proposals/minor.py`): a rest, or a weight within 5 %
of the working weight. Everything else waits for the user's approval."""

from decimal import Decimal
from typing import Any, get_args

import pytest
from pydantic import TypeAdapter

from trainsync.modules.proposals.minor import is_minor
from trainsync.modules.training.program_diff import DiffEntry

ENTRY: TypeAdapter[DiffEntry] = TypeAdapter(DiffEntry)
PLANNED = {
    "exercise_id": 20,
    "sets": 3,
    "rep_min": 8,
    "rep_max": 12,
    "rest_seconds": 90,
    "start_weight_kg": 60.0,
    "progression": "double",
}
DAY = {"name": "Upper", "weekday": 0, "start_time": "18:00:00", "exercises": [PLANNED]}
AT = {"day_index": 0, "position": 0, "exercise_id": 20}


def weight(before: float | None, after: float | None) -> dict[str, Any]:
    return {"type": "weight_changed", **AT, "before": before, "after": after}


def rest(before: int, after: int) -> dict[str, Any]:
    return {"type": "rest_changed", **AT, "before": before, "after": after}


# (change, working weight, minor). The start weight the change replaces (60) is far from the
# working weight (100) in every weight case: 5 % of 100 is 5.
WEIGHTS = {
    "a rest": (rest(90, 180), None, True),
    "5.00 % up": (weight(60, 105), "100", True),
    "5.00 % down": (weight(60, 95), "100", True),
    "5.01 % up": (weight(60, 105.01), "100", False),
    "5.01 % down": (weight(60, 94.99), "100", False),
    "within 5 % of the old start weight only": (weight(60, 62.5), "100", False),
    "no weight any more": (weight(60, None), "100", False),
    "a working weight of 0": (weight(60, 0), "0", False),
    "no working weight": (weight(60, 60.5), None, False),
}
# The fourteen kinds that are never minor, each in its smallest form.
OTHERS: dict[str, dict[str, Any]] = {
    "program_renamed": {"before": "A", "after": "B"},
    "goal_changed": {"before": "strength", "after": "general"},
    "weeks_changed": {"before": 8, "after": 9},
    "day_added": {"day_index": 1, "day": DAY},
    "day_removed": {"day_index": 1, "day": DAY},
    "day_renamed": {"day_index": 0, "before": "A", "after": "B"},
    "day_rescheduled": {
        "day_index": 0,
        "before": {"weekday": 0, "start_time": None},
        "after": {"weekday": 1, "start_time": None},
    },
    "exercise_added": {"day_index": 0, "position": 0, "exercise": PLANNED},
    "exercise_removed": {"day_index": 0, "position": 0, "exercise": PLANNED},
    "exercise_swapped": {"day_index": 0, "position": 0, "before": PLANNED, "after": PLANNED},
    "exercises_reordered": {"day_index": 0, "before": [20, 30], "after": [30, 20]},
    "sets_changed": {**AT, "before": 3, "after": 4},
    "reps_changed": {
        **AT,
        "before": {"rep_min": 8, "rep_max": 12},
        "after": {"rep_min": 8, "rep_max": 13},
    },
    "progression_changed": {**AT, "before": "double", "after": "none"},
}


@pytest.mark.parametrize("case", list(WEIGHTS))
def test_a_rest_and_a_weight_within_five_percent_are_minor(case: str) -> None:
    change, working_kg, minor = WEIGHTS[case]
    working = None if working_kg is None else Decimal(working_kg)
    assert is_minor(ENTRY.validate_python(change), working) is minor


@pytest.mark.parametrize("kind", list(OTHERS))
def test_no_other_kind_is_minor(kind: str) -> None:
    change = ENTRY.validate_python({"type": kind, **OTHERS[kind]})
    assert is_minor(change, Decimal("100")) is False


def test_the_tables_name_every_kind() -> None:
    union, _ = get_args(DiffEntry)
    kinds = {get_args(model.model_fields["type"].annotation)[0] for model in get_args(union)}
    assert kinds == OTHERS.keys() | {"rest_changed", "weight_changed"}
    assert len(kinds) == 16
