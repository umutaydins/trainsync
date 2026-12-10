"""P9.14 spec, item 2: the projection of a Hevy workout (ADR 0040, "Workout import, in detail";
section 3 of the plan in `docs/log/P9.14-brief.md`). Invented workouts only, written as the JSON
Hevy sends and read with the client's model."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from trainsync.integrations.hevy.models import Workout
from trainsync.modules.hevy.models import SkipReason
from trainsync.modules.hevy.projection import (
    Projection,
    TemplateLink,
    imported_workout,
    project,
    to_resolve,
    workout_client_id,
)
from trainsync.modules.training.client_ids import CLIENT_ID_NAMESPACE
from trainsync.modules.training.models import WorkoutSource
from trainsync.modules.training.repository import ImportedWorkout

START = datetime(2026, 11, 2, 17, 0, tzinfo=UTC)
END = START + timedelta(hours=1)
ZERO = Decimal("0.00")
TWENTY = Decimal("20.00")

# Template ids of the fixtures, and the trainsync exercises their links point at.
LINKS = {
    "T-W": TemplateLink("weight_reps", 101),
    "T-W2": TemplateLink("weight_reps", 101),
    "T-R": TemplateLink("reps_only", 102),
    "T-D": TemplateLink("duration", 103),
}


def _at(minutes: int) -> datetime:
    return START + timedelta(minutes=minutes)


def _hevy_time(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _set(index: int = 0, **values: Any) -> dict[str, Any]:
    """A Hevy set: `normal`, 20 kg x 8, unless `values` say otherwise."""
    hevy_set: dict[str, Any] = {
        "index": index,
        "type": "normal",
        "weight_kg": 20,
        "reps": 8,
        "distance_meters": None,
        "duration_seconds": None,
        "rpe": None,
        "custom_metric": None,
    }
    return hevy_set | values


def _exercise(
    template_id: str, sets: list[dict[str, Any]], index: int = 0, superset_id: int | None = None
) -> dict[str, Any]:
    return {
        "index": index,
        "title": f"Exercise {template_id}",
        "notes": None,
        "exercise_template_id": template_id,
        "superset_id": superset_id,
        "sets": sets,
    }


def _workout(
    *exercises: dict[str, Any],
    workout_id: str = "W-1",
    start: datetime = START,
    end: datetime = END,
    title: str = "Push",
    description: str | None = None,
) -> Workout:
    return Workout.model_validate(
        {
            "id": workout_id,
            "title": title,
            "routine_id": None,
            "description": description,
            "start_time": _hevy_time(start),
            "end_time": _hevy_time(end),
            "updated_at": _hevy_time(end),
            "created_at": _hevy_time(end),
            "exercises": list(exercises),
        }
    )


def _set_id(exercise: int, position: int, workout_id: str = "W-1") -> uuid.UUID:
    return uuid.uuid5(CLIENT_ID_NAMESPACE, f"hevy:{workout_id}:{exercise}:{position}")


def _loads(projection: Projection) -> list[tuple[int, Decimal]]:
    """(reps, weight) of each projected set, in workout order."""
    return [(values.reps, values.weight_kg) for _, values in projection.sets]


# ---------------------------------------------------------------- weight by template type


@pytest.mark.parametrize(
    ("hevy_type", "loads", "skipped"),
    [
        pytest.param("weight_reps", [(8, TWENTY)], {}, id="weight_reps"),
        pytest.param("reps_only", [(8, TWENTY)], {}, id="reps_only"),
        pytest.param("bodyweight_weighted", [(8, TWENTY)], {}, id="bodyweight_weighted"),
        pytest.param("bodyweight_reps", [(8, TWENTY)], {}, id="bodyweight_reps"),
        pytest.param("bodyweight_assisted", [(8, ZERO)], {}, id="bodyweight_assisted"),
        pytest.param("bodyweight_assisted_reps", [(8, ZERO)], {}, id="bodyweight_assisted_reps"),
        *(
            pytest.param(name, [], {SkipReason.NOT_PROJECTED_TYPE: 1}, id=name)
            for name in (
                "duration",
                "distance_duration",
                "short_distance_weight",
                "floors_duration",
                "steps_duration",
                "weight_duration",
            )
        ),
        pytest.param("kettlebell_flow", [], {SkipReason.UNKNOWN_TYPE: 1}, id="kettlebell_flow"),
    ],
)
def test_each_type_name(
    hevy_type: str, loads: list[tuple[int, Decimal]], skipped: dict[SkipReason, int]
) -> None:
    hevy_set = _set(weight_kg=20, reps=8, duration_seconds=30, distance_meters=100)
    workout = _workout(_exercise("T-X", [hevy_set]))

    projection = project(workout, {"T-X": TemplateLink(hevy_type, 101)})

    assert _loads(projection) == loads
    assert all(values.exercise_id == 101 for _, values in projection.sets)
    assert dict(projection.skipped) == skipped
    assert projection.unlinked == frozenset()


@pytest.mark.parametrize(
    "hevy_type", ["weight_reps", "reps_only", "bodyweight_weighted", "bodyweight_reps"]
)
def test_a_null_weight_is_zero(hevy_type: str) -> None:
    workout = _workout(_exercise("T-X", [_set(weight_kg=None, reps=10)]))

    projection = project(workout, {"T-X": TemplateLink(hevy_type, 101)})

    assert _loads(projection) == [(10, ZERO)]
    assert dict(projection.skipped) == {}


# ---------------------------------------------------------------- skip reasons


def test_a_set_without_a_link() -> None:
    workout = _workout(
        _exercise("T-X", [_set()], index=0),
        _exercise("T-W", [_set(weight_kg=60)], index=1),
    )

    projection = project(workout, LINKS)

    assert _loads(projection) == [(8, Decimal("60"))]
    assert dict(projection.skipped) == {SkipReason.NO_LINK: 1}
    assert projection.unlinked == frozenset({"T-X"})


@pytest.mark.parametrize(
    ("values", "reason"),
    [
        pytest.param({"reps": None}, SkipReason.NO_REPS, id="no reps"),
        pytest.param({"reps": 101}, SkipReason.REPS_OUT_OF_RANGE, id="reps 101"),
        pytest.param({"reps": -1}, SkipReason.REPS_OUT_OF_RANGE, id="reps -1"),
        pytest.param({"weight_kg": 500.006}, SkipReason.WEIGHT_OUT_OF_RANGE, id="500.006"),
        pytest.param({"weight_kg": -2.5}, SkipReason.WEIGHT_OUT_OF_RANGE, id="-2.5"),
        pytest.param({"weight_kg": 502.5}, SkipReason.WEIGHT_OUT_OF_RANGE, id="502.5"),
        pytest.param({"weight_kg": 1e30}, SkipReason.WEIGHT_OUT_OF_RANGE, id="1e30"),
        pytest.param({"weight_kg": float("inf")}, SkipReason.WEIGHT_OUT_OF_RANGE, id="infinite"),
    ],
)
def test_a_set_outside_the_table_s_rules_is_skipped(
    values: dict[str, Any], reason: SkipReason
) -> None:
    workout = _workout(_exercise("T-W", [_set(**values)]))

    projection = project(workout, LINKS)

    assert projection.sets == ()
    assert dict(projection.skipped) == {reason: 1}


@pytest.mark.parametrize(
    ("values", "load"),
    [
        pytest.param({"reps": 100}, (100, TWENTY), id="reps 100"),
        pytest.param({"reps": 0}, (0, TWENTY), id="reps 0"),
        pytest.param({"weight_kg": 500.004}, (8, Decimal("500.00")), id="500.004"),
        pytest.param({"weight_kg": 0}, (8, ZERO), id="weight 0"),
    ],
)
def test_values_at_the_bounds_are_projected(
    values: dict[str, Any], load: tuple[int, Decimal]
) -> None:
    workout = _workout(_exercise("T-W", [_set(**values)]))

    projection = project(workout, LINKS)

    assert _loads(projection) == [load]
    assert dict(projection.skipped) == {}


@pytest.mark.parametrize(
    "link",
    [
        pytest.param(TemplateLink("weight_reps", None), id="no exercise"),
        pytest.param(TemplateLink("weight_reps", None, pending=True), id="pending, not made"),
    ],
)
def test_a_set_without_an_exercise_is_untracked(link: TemplateLink) -> None:
    workout = _workout(_exercise("T-U", [_set()]))

    projection = project(workout, {"T-U": link})

    assert projection.sets == ()
    assert dict(projection.skipped) == {SkipReason.UNTRACKED: 1}


@pytest.mark.parametrize(
    ("links", "values", "reason"),
    [
        pytest.param(
            {},
            {"weight_kg": None, "reps": None, "duration_seconds": 60},
            SkipReason.NO_LINK,
            id="unlinked duration set",
        ),
        pytest.param(
            {"T-U": TemplateLink("duration", None)},
            {"weight_kg": None, "reps": None, "duration_seconds": 60},
            SkipReason.NOT_PROJECTED_TYPE,
            id="duration set without exercise",
        ),
        pytest.param(
            {"T-U": TemplateLink("weight_reps", None)},
            {"reps": None},
            SkipReason.NO_REPS,
            id="no reps without exercise",
        ),
    ],
)
def test_the_first_rule_that_fails_names_the_reason(
    links: dict[str, TemplateLink], values: dict[str, Any], reason: SkipReason
) -> None:
    workout = _workout(_exercise("T-U", [_set(**values)]))

    assert dict(project(workout, links).skipped) == {reason: 1}


# ---------------------------------------------------------------- sets


def test_only_a_warmup_set_is_a_warm_up() -> None:
    kinds = ["warmup", "normal", "failure", "dropset", "cluster"]
    workout = _workout(_exercise("T-W", [_set(n, type=kind) for n, kind in enumerate(kinds)]))

    projection = project(workout, LINKS)

    assert [values.is_warmup for _, values in projection.sets] == [True, False, False, False, False]


@pytest.mark.parametrize(
    "listed",
    [pytest.param("in order", id="in order"), pytest.param("reversed", id="given out of order")],
)
def test_a_superset_keeps_workout_order(listed: str) -> None:
    a_sets = [_set(0, weight_kg=60), _set(1, weight_kg=70)]
    b_sets = [_set(0, reps=10, weight_kg=None), _set(1, reps=12, weight_kg=None)]
    if listed == "reversed":
        a_sets.reverse()
        b_sets.reverse()
    a = _exercise("T-W", a_sets, index=0, superset_id=0)
    b = _exercise("T-R", b_sets, index=1, superset_id=0)
    workout = _workout(a, b) if listed == "in order" else _workout(b, a)

    projection = project(workout, LINKS)

    assert [cid for cid, _ in projection.sets] == [
        _set_id(0, 0),
        _set_id(0, 1),
        _set_id(1, 0),
        _set_id(1, 1),
    ]
    assert [(v.exercise_id, v.reps, v.weight_kg) for _, v in projection.sets] == [
        (101, 8, Decimal(60)),
        (101, 8, Decimal(70)),
        (102, 10, ZERO),
        (102, 12, ZERO),
    ]
    assert [v.completed_at for _, v in projection.sets] == [_at(15), _at(30), _at(45), _at(60)]


@pytest.mark.parametrize(
    ("exercises", "indexes"),
    [
        pytest.param(
            [
                _exercise("T-W", [_set(0), _set(1), _set(2)], index=0),
                _exercise("T-R", [_set(0)], index=1),
                _exercise("T-W", [_set(0), _set(1)], index=2),
            ],
            [(101, 0), (101, 1), (101, 2), (102, 0), (101, 3), (101, 4)],
            id="the same template twice",
        ),
        pytest.param(
            [
                _exercise("T-W", [_set(0), _set(1)], index=0),
                _exercise("T-W2", [_set(0), _set(1)], index=1),
            ],
            [(101, 0), (101, 1), (101, 2), (101, 3)],
            id="two templates, one exercise",
        ),
    ],
)
def test_set_index_runs_per_trainsync_exercise(
    exercises: list[dict[str, Any]], indexes: list[tuple[int, int]]
) -> None:
    projection = project(_workout(*exercises), LINKS)

    assert [(v.exercise_id, v.set_index) for _, v in projection.sets] == indexes


def test_a_set_index_counts_only_projected_sets() -> None:
    workout = _workout(_exercise("T-W", [_set(0, reps=None), _set(1), _set(2)]))

    projection = project(workout, LINKS)

    assert [v.set_index for _, v in projection.sets] == [0, 1]


@pytest.mark.parametrize(
    ("sets", "end", "times", "ended_at"),
    [
        pytest.param(4, END, [_at(15), _at(30), _at(45), _at(60)], END, id="four sets in an hour"),
        pytest.param(1, END, [END], END, id="one set"),
        pytest.param(2, START, [START, START], START, id="end equals start"),
        pytest.param(2, _at(-10), [START, START], START, id="end before start"),
    ],
)
def test_completed_at_is_spaced_evenly(
    sets: int, end: datetime, times: list[datetime], ended_at: datetime
) -> None:
    workout = _workout(_exercise("T-W", [_set(n) for n in range(sets)]), end=end)

    projection = project(workout, LINKS)

    assert [v.completed_at for _, v in projection.sets] == times
    assert projection.workout.started_at == START
    assert projection.workout.ended_at == ended_at


def test_a_skipped_set_keeps_its_slot() -> None:
    workout = _workout(_exercise("T-W", [_set(0), _set(1, reps=None), _set(2)]))

    projection = project(workout, LINKS)

    assert [v.completed_at for _, v in projection.sets] == [_at(20), _at(60)]


# ---------------------------------------------------------------- the workout and its ids


def test_the_workout() -> None:
    workout = _workout(_exercise("T-W", [_set()]), workout_id="W-1")
    expected = ImportedWorkout(
        client_id=uuid.uuid5(CLIENT_ID_NAMESPACE, "hevy:W-1"),
        started_at=START,
        ended_at=END,
        notes="Push",
        source=WorkoutSource.HEVY,
    )

    assert workout_client_id("W-1") == expected.client_id
    assert imported_workout(workout) == expected
    assert project(workout, LINKS).workout == expected


def test_set_ids_name_the_workout_the_exercise_and_the_set() -> None:
    workout = _workout(
        _exercise("T-R", [_set(0)], index=0),
        _exercise("T-W", [_set(0), _set(1), _set(2)], index=1),
        workout_id="W-1",
    )

    projection = project(workout, LINKS)

    assert projection.sets[-1][0] == uuid.uuid5(CLIENT_ID_NAMESPACE, "hevy:W-1:1:2")
    assert [cid for cid, _ in projection.sets] == [
        _set_id(0, 0),
        _set_id(1, 0),
        _set_id(1, 1),
        _set_id(1, 2),
    ]
    other = project(_workout(_exercise("T-W", [_set(0)]), workout_id="W-2"), LINKS)
    assert other.sets[0][0] == _set_id(0, 0, workout_id="W-2") != _set_id(0, 0)


@pytest.mark.parametrize(
    "remaining",
    [
        pytest.param([(0, 70), (1, 80)], id="Hevy numbers the rest 0, 1"),
        pytest.param([(1, 70), (2, 80)], id="Hevy keeps the numbers 1, 2"),
        pytest.param([(0, 70), (0, 80)], id="Hevy repeats a number"),
    ],
)
def test_a_set_removed_at_hevy(remaining: list[tuple[int, int]]) -> None:
    before = project(
        _workout(
            _exercise("T-W", [_set(0, weight_kg=60), _set(1, weight_kg=70), _set(2, weight_kg=80)])
        ),
        LINKS,
    )
    after = project(
        _workout(_exercise("T-W", [_set(n, weight_kg=kg) for n, kg in remaining])), LINKS
    )

    assert [cid for cid, _ in before.sets[:2]] == [_set_id(0, 0), _set_id(0, 1)]
    assert [cid for cid, _ in after.sets] == [_set_id(0, 0), _set_id(0, 1)]
    assert _loads(after) == [(8, Decimal(70)), (8, Decimal(80))]


# ---------------------------------------------------------------- values


@pytest.mark.parametrize(
    ("values", "weight", "rpe"),
    [
        pytest.param(
            {"weight_kg": 82.499, "rpe": 8.55}, Decimal("82.50"), Decimal("8.6"), id="82.499, 8.55"
        ),
        pytest.param({"rpe": 11}, TWENTY, None, id="rpe 11"),
        pytest.param({"rpe": 0.5}, TWENTY, None, id="rpe 0.5"),
        pytest.param({"rpe": float("nan")}, TWENTY, None, id="rpe not a number"),
    ],
)
def test_rounding(values: dict[str, Any], weight: Decimal, rpe: Decimal | None) -> None:
    workout = _workout(_exercise("T-W", [_set(**values)]))

    ((_, projected),) = project(workout, LINKS).sets

    assert projected.weight_kg == weight
    assert projected.rpe == rpe
    assert projected.rest_seconds is None


@pytest.mark.parametrize(
    ("title", "description", "notes"),
    [
        pytest.param(" Push ", " felt good\n", "Push\nfelt good", id="with a description"),
        pytest.param("Push", None, "Push", id="without"),
        pytest.param("Push", "  ", "Push", id="blank description"),
    ],
)
def test_notes(title: str, description: str | None, notes: str) -> None:
    workout = _workout(_exercise("T-W", [_set()]), title=title, description=description)

    assert project(workout, LINKS).workout.notes == notes


# ---------------------------------------------------------------- to_resolve and determinism


@pytest.mark.parametrize(
    ("link", "sets", "expected"),
    [
        pytest.param(
            TemplateLink("weight_reps", None, pending=True),
            [_set(0, reps=None), _set(1)],
            frozenset({"T-P"}),
            id="pending with a projectable set",
        ),
        pytest.param(
            TemplateLink("duration", None, pending=True),
            [_set(0, reps=None, duration_seconds=60)],
            frozenset(),
            id="pending duration",
        ),
        pytest.param(
            TemplateLink("weight_reps", None, pending=True),
            [_set(0, reps=None), _set(1, reps=None)],
            frozenset(),
            id="pending without reps",
        ),
        pytest.param(TemplateLink("weight_reps", 101), [_set(0)], frozenset(), id="builtin link"),
        pytest.param(
            TemplateLink("weight_reps", None), [_set(0)], frozenset(), id="link without exercise"
        ),
    ],
)
def test_to_resolve(
    link: TemplateLink, sets: list[dict[str, Any]], expected: frozenset[str]
) -> None:
    workout = _workout(
        _exercise("T-P", sets, index=0),
        _exercise("T-X", [_set(0)], index=1),
    )

    assert to_resolve(workout, {"T-P": link}) == expected


@pytest.mark.parametrize(
    "links",
    [
        pytest.param(LINKS, id="the same input twice"),
        pytest.param(dict(reversed(LINKS.items())), id="links in another order"),
    ],
)
def test_the_same_input_gives_the_same_projection(links: dict[str, TemplateLink]) -> None:
    workout = _workout(
        _exercise("T-W", [_set(0), _set(1, reps=None)], index=0),
        _exercise("T-D", [_set(0, duration_seconds=60)], index=1),
        _exercise("T-R", [_set(0), _set(1)], index=2),
        _exercise("T-X", [_set(0)], index=3),
        _exercise("T-W2", [_set(0, rpe=9)], index=4),
    )
    first = project(workout, LINKS)

    assert project(workout, links) == first
    assert dict(first.skipped) == {
        SkipReason.NO_LINK: 1,
        SkipReason.NOT_PROJECTED_TYPE: 1,
        SkipReason.NO_REPS: 1,
    }
