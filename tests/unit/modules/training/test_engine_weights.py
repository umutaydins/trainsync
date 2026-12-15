"""P9.5, ADR 0045: which places of a program day carry a start weight that an approved proposal set
and no session has used yet. Pure: the program's versions, oldest first, and when each exercise
was last trained there."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from trainsync.modules.training.engine_weights import Place, engine_weights, places
from trainsync.modules.training.models import ChangeSource, ProgramVersion

D = Decimal
USER, ENGINE, LLM = ChangeSource.USER, ChangeSource.ENGINE, ChangeSource.LLM
SQUAT, BENCH, CURL = 1, 20, 30
# Version n was written on the n-th Sunday evening; the sessions are the Mondays around it.
FIRST = datetime(2026, 11, 22, 20, 37, tzinfo=UTC)
Days = list[list[dict[str, Any]]]


def written(number: int) -> datetime:
    return FIRST + timedelta(weeks=number - 1)


def monday_after(number: int) -> datetime:
    return written(number) + timedelta(hours=21)


def ex(exercise_id: int, kg: float | None, **dose: Any) -> dict[str, Any]:
    planned = {"sets": 3, "rep_min": 5, "rep_max": 8, "rest_seconds": 180, "progression": "double"}
    return {"exercise_id": exercise_id, "start_weight_kg": kg, **planned, **dose}


def history(*steps: tuple[ChangeSource, Days]) -> list[ProgramVersion]:
    """Versions 1, 2, … of a program with these days, each by this source."""
    return [
        ProgramVersion(
            version=number,
            change_source=source.value,
            created_at=written(number),
            snapshot={
                "format": 1,
                "name": "Lower/Upper",
                "goal": "strength",
                "weeks": 8,
                "days": [
                    {"name": f"Day {i}", "weekday": None, "start_time": None, "exercises": day}
                    for i, day in enumerate(days)
                ],
            },
        )
        for number, (source, days) in enumerate(steps, start=1)
    ]


OTHER_DAY = [ex(SQUAT, 70)]
BASE: Days = [[ex(SQUAT, 60), ex(BENCH, 50)], OTHER_DAY]
LIGHTER: Days = [[ex(SQUAT, 90), ex(BENCH, 50)], OTHER_DAY]
TWICE: Days = [[ex(SQUAT, 100), ex(BENCH, 50), ex(SQUAT, 60)]]
BEFORE, AFTER = monday_after(1), monday_after(2)  # sessions around version 2
NINETY = {Place(SQUAT, 0): D(90)}


def weights(
    steps: list[tuple[ChangeSource, Days]], trained: dict[int, datetime], day_index: int = 0
) -> dict[Place, Decimal]:
    return engine_weights(history(*steps), day_index, trained)


@pytest.mark.parametrize("source", [ENGINE, LLM])
def test_a_weight_an_approved_proposal_changed_is_the_next_one(source: ChangeSource) -> None:
    assert weights([(USER, BASE), (source, LIGHTER)], {SQUAT: BEFORE, BENCH: BEFORE}) == NINETY


def test_a_user_s_own_edit_is_not() -> None:
    assert weights([(USER, BASE), (USER, LIGHTER)], {SQUAT: BEFORE}) == {}


@pytest.mark.parametrize(
    ("trained", "expected"),
    [
        pytest.param({SQUAT: AFTER}, {}, id="a session after the version"),
        pytest.param({SQUAT: BEFORE}, NINETY, id="a session before it"),
        pytest.param({}, NINETY, id="no session there"),
        pytest.param({SQUAT: BEFORE, BENCH: AFTER}, NINETY, id="another exercise after it"),
    ],
)
def test_it_ends_with_the_first_session_after_the_version(
    trained: dict[int, datetime], expected: dict[Place, Decimal]
) -> None:
    assert weights([(USER, BASE), (ENGINE, LIGHTER)], trained) == expected


SWAPPED: Days = [[ex(CURL, 25), ex(BENCH, 50)], OTHER_DAY]
ADDED: Days = [[ex(SQUAT, 60), ex(BENCH, 50), ex(CURL, 25)], OTHER_DAY]
SWAPPED_BESIDE: Days = [[ex(SQUAT, 90), ex(CURL, 25)], OTHER_DAY]
NEW_DAY: Days = [*BASE, [ex(CURL, 25)]]
NO_WEIGHT: Days = [[ex(SQUAT, None), ex(BENCH, 50)], OTHER_DAY]


@pytest.mark.parametrize(
    ("days", "day_index", "expected"),
    [
        pytest.param(SWAPPED, 0, {}, id="a swap"),
        pytest.param(ADDED, 0, {}, id="an addition"),
        pytest.param(NEW_DAY, 2, {}, id="a new day"),
        pytest.param(SWAPPED_BESIDE, 0, NINETY, id="a swap beside a weight"),
        pytest.param(NO_WEIGHT, 0, {}, id="a weight taken away"),
    ],
)
def test_only_a_changed_weight_counts(
    days: Days, day_index: int, expected: dict[Place, Decimal]
) -> None:
    """A swapped or added exercise may have been lifted months ago at another weight (A1)."""
    trained = {SQUAT: BEFORE, BENCH: BEFORE, CURL: BEFORE}
    assert weights([(USER, BASE), (ENGINE, days)], trained, day_index) == expected


HEAVIER: Days = [[ex(SQUAT, 95), ex(BENCH, 50)], OTHER_DAY]
OTHER_DOSE: Days = [[ex(SQUAT, 90, sets=2, rep_min=8, rep_max=8), ex(BENCH, 55)], [ex(SQUAT, 75)]]
TURNED: Days = [[ex(BENCH, 50), ex(SQUAT, 90)], OTHER_DAY]
EMPTY: Days = [[], OTHER_DAY]


@pytest.mark.parametrize(
    ("later", "expected"),
    [
        pytest.param([(USER, HEAVIER)], {}, id="the weight there"),
        pytest.param([(USER, BASE)], {}, id="the weight there, put back"),
        pytest.param([(USER, SWAPPED)], {}, id="the exercise there"),
        pytest.param([(USER, EMPTY)], {}, id="no exercise there"),
        pytest.param([(USER, SWAPPED), (USER, LIGHTER)], {}, id="the exercise and back"),
        pytest.param([(USER, OTHER_DOSE)], NINETY, id="another dose, and other weights"),
        pytest.param([(USER, TURNED)], NINETY, id="the order of the day"),
        pytest.param([(ENGINE, HEAVIER)], {Place(SQUAT, 0): D(95)}, id="another engine weight"),
    ],
)
def test_a_later_version_of_the_place(
    later: list[tuple[ChangeSource, Days]], expected: dict[Place, Decimal]
) -> None:
    steps = [(USER, BASE), (ENGINE, LIGHTER), *later]
    assert weights(steps, {SQUAT: BEFORE, BENCH: BEFORE}) == expected


def test_a_later_engine_weight_waits_for_its_own_session() -> None:
    """A session between the two versions used the first weight, not the second."""
    steps = [(USER, BASE), (ENGINE, LIGHTER), (ENGINE, HEAVIER)]
    assert weights(steps, {SQUAT: AFTER}) == {Place(SQUAT, 0): D(95)}
    assert weights(steps, {SQUAT: monday_after(3)}) == {}


def test_a_place_is_the_day_and_the_occurrence() -> None:
    other = [(USER, BASE), (ENGINE, [BASE[0], [ex(SQUAT, 65)]])]
    assert weights(other, {SQUAT: BEFORE}) == {}
    assert weights(other, {SQUAT: BEFORE}, day_index=1) == {Place(SQUAT, 0): D(65)}
    back_off = [[ex(SQUAT, 100), ex(BENCH, 50), ex(SQUAT, 55)]]
    twice = [(USER, TWICE), (ENGINE, back_off)]
    assert weights(twice, {SQUAT: BEFORE}) == {Place(SQUAT, 1): D(55)}
    assert places([SQUAT, BENCH, SQUAT]) == [Place(SQUAT, 0), Place(BENCH, 0), Place(SQUAT, 1)]


def test_a_day_that_is_gone_has_no_weights() -> None:
    other_lighter: Days = [BASE[0], [ex(SQUAT, 65)]]
    steps = [(USER, BASE), (ENGINE, other_lighter), (USER, [BASE[0]])]
    assert weights(steps, {SQUAT: BEFORE}, day_index=1) == {}


def test_the_first_version_given_is_what_the_next_is_compared_with() -> None:
    """What it changed itself is older than the sessions asked about."""
    versions = history((USER, BASE), (ENGINE, LIGHTER), (USER, OTHER_DOSE))
    assert engine_weights(versions[1:], 0, {SQUAT: BEFORE}) == {}
    assert engine_weights([], 0, {}) == {}
