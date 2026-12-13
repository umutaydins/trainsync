"""The projection of a Hevy workout (ADR 0040, "Raw plus projection", "Workout import, in
detail"): a workout as Hevy sent it and the user's links in; the trainsync workout, its sets and
the sets that are not stored, counted by reason, out.

Pure: no session, no clock, no I/O. The same workout and links give the same projection on every
run, so a re-projection that nothing changed writes no row. Every value it gives keeps the checks
of `workout_sets`.
"""

import math
import uuid
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from operator import attrgetter

from trainsync.integrations.hevy.models import Workout, WorkoutSet
from trainsync.modules.hevy.models import SkipReason
from trainsync.modules.training.client_ids import client_id
from trainsync.modules.training.models import WorkoutSource
from trainsync.modules.training.repository import ImportedWorkout, SetValues

# How a set is read, by the type of its template (P9.14, D1). Hevy's API sends other names than
# its document, so both are read (docs/research/hevy-real-api-observations.md, implication 8).
# The weight sent, 0 when it is null (a bodyweight set, as `bw` in the bot):
WEIGHT_SENT = frozenset({"weight_reps", "reps_only", "bodyweight_weighted", "bodyweight_reps"})
# Always 0: assistance is not load.
NO_LOAD = frozenset({"bodyweight_assisted", "bodyweight_assisted_reps"})
# Known, and not weight x reps: not stored (`not_projected_type`).
NOT_PROJECTED = frozenset(
    {
        "duration",
        "distance_duration",
        "short_distance_weight",
        "floors_duration",
        "steps_duration",
        "weight_duration",
    }
)
# Any other name is not stored either (`unknown_type`).
KNOWN_TYPES = WEIGHT_SENT | NO_LOAD | NOT_PROJECTED

WARMUP = "warmup"  # Hevy's set type; `normal`, `failure`, `dropset` and any other are working sets

# The checks and column types of `workout_sets` (`WorkoutSet` in `training/models.py`).
MAX_REPS = 100
ZERO_KG = Decimal("0.00")
MAX_WEIGHT_KG = Decimal(500)
MIN_RPE, MAX_RPE = Decimal(1), Decimal(10)
CENT = Decimal("0.01")  # weight_kg numeric(6, 2)
TENTH = Decimal("0.1")  # rpe numeric(3, 1)
# Far outside every range above, and small enough to round within Decimal's 28 digits.
TOO_LARGE = 1e20

ONE_MICROSECOND = timedelta(microseconds=1)


@dataclass(frozen=True, slots=True)
class TemplateLink:
    """What the projection reads of a Hevy template's link (`hevy_exercise_links`)."""

    hevy_type: str
    # None: no trainsync exercise (untracked, not tracked, or a `pending` link not made yet).
    exercise_id: int | None
    # Its exercise is made when a set of it is first projected (`to_resolve`).
    pending: bool = False


@dataclass(frozen=True, slots=True)
class Projection:
    workout: ImportedWorkout
    # (client id, values), in workout order.
    sets: tuple[tuple[uuid.UUID, SetValues], ...]
    # Only the reasons that occurred, each with a count above 0, in the order of `SkipReason`.
    skipped: Mapping[SkipReason, int]
    # The templates of the sets skipped as `no_link`: the template sync repairs them (R10).
    unlinked: frozenset[str]


@dataclass(frozen=True, slots=True)
class _Load:
    exercise_id: int
    reps: int
    weight_kg: Decimal


def workout_client_id(hevy_workout_id: str) -> uuid.UUID:
    """The client id of a Hevy workout's `workouts` row: the same on every import."""
    return client_id(f"hevy:{hevy_workout_id}")


def imported_workout(workout: Workout) -> ImportedWorkout:
    """The `workouts` row of a Hevy workout. It always has an end, so it is never the user's open
    workout; an end before the start counts as the start."""
    description = (workout.description or "").strip()
    return ImportedWorkout(
        client_id=workout_client_id(workout.id),
        started_at=workout.start_time,
        ended_at=max(workout.end_time, workout.start_time),
        notes="\n".join(part for part in (workout.title.strip(), description) if part),
        source=WorkoutSource.HEVY,
    )


def to_resolve(workout: Workout, links: Mapping[str, TemplateLink]) -> frozenset[str]:
    """The `pending` templates with at least one set that passes rules 1 to 6: the exercises
    `resolve` makes before `project` (A4). Such a set fails rule 7 alone while its exercise is
    not made."""
    return frozenset(
        template_id
        for _, _, template_id, hevy_set in _in_order(workout)
        if (link := links.get(template_id)) is not None
        and link.pending
        and _verdict(link, hevy_set) is SkipReason.UNTRACKED
    )


def project(workout: Workout, links: Mapping[str, TemplateLink]) -> Projection:
    """The workout, its sets and the skipped sets by reason (plan 3.2 to 3.4). Called after
    `resolve`, with the links it answered: a `pending` link it made no exercise for is
    `untracked`."""
    imported = imported_workout(workout)
    ordered = _in_order(workout)
    sets: list[tuple[uuid.UUID, SetValues]] = []
    skipped: Counter[SkipReason] = Counter()
    unlinked: set[str] = set()
    next_index: dict[int, int] = {}  # per trainsync exercise
    for slot, (exercise, position, template_id, hevy_set) in enumerate(ordered):
        verdict = _verdict(links.get(template_id), hevy_set)
        if isinstance(verdict, SkipReason):
            skipped[verdict] += 1
            if verdict is SkipReason.NO_LINK:
                unlinked.add(template_id)
            continue
        set_index = next_index.get(verdict.exercise_id, 0)
        next_index[verdict.exercise_id] = set_index + 1
        values = SetValues(
            exercise_id=verdict.exercise_id,
            set_index=set_index,
            reps=verdict.reps,
            weight_kg=verdict.weight_kg,
            completed_at=_completed_at(imported, slot, len(ordered)),
            rpe=_rpe(hevy_set.rpe),
            is_warmup=hevy_set.type == WARMUP,
            rest_seconds=None,  # Hevy sends no rest of its own for a set
        )
        sets.append((client_id(f"hevy:{workout.id}:{exercise}:{position}"), values))
    return Projection(
        workout=imported,
        sets=tuple(sets),
        skipped={reason: skipped[reason] for reason in SkipReason if skipped[reason]},
        unlinked=frozenset(unlinked),
    )


def _in_order(workout: Workout) -> list[tuple[int, int, str, WorkoutSet]]:
    """(exercise position, set position, template id, set), in workout order: exercises by
    Hevy's `index`, the sets of each by theirs, equal numbers in their place in the list (a
    stable sort). The positions, not Hevy's numbers, name a set's client id (Q8)."""
    return [
        (exercise_position, set_position, exercise.exercise_template_id, hevy_set)
        for exercise_position, exercise in enumerate(sorted(workout.exercises, key=_by_index))
        for set_position, hevy_set in enumerate(sorted(exercise.sets, key=_by_index))
    ]


_by_index = attrgetter("index")


def _verdict(link: TemplateLink | None, hevy_set: WorkoutSet) -> SkipReason | _Load:
    """Rules 1 to 7 of a set (plan 3.2), in their order: the first it fails, or what it stores."""
    if link is None:
        return SkipReason.NO_LINK
    if link.hevy_type not in KNOWN_TYPES:
        return SkipReason.UNKNOWN_TYPE
    if link.hevy_type in NOT_PROJECTED:
        return SkipReason.NOT_PROJECTED_TYPE
    if hevy_set.reps is None:
        return SkipReason.NO_REPS
    if not 0 <= hevy_set.reps <= MAX_REPS:
        return SkipReason.REPS_OUT_OF_RANGE
    weight = _weight(link.hevy_type, hevy_set.weight_kg)
    if weight is None or not ZERO_KG <= weight <= MAX_WEIGHT_KG:
        return SkipReason.WEIGHT_OUT_OF_RANGE
    if link.exercise_id is None:
        return SkipReason.UNTRACKED
    return _Load(link.exercise_id, hevy_set.reps, weight)


def _weight(hevy_type: str, weight_kg: float | None) -> Decimal | None:
    """The load of a set of a projected type, rounded half up to 0.01 kg: 0 for assistance and
    for a weight Hevy left null; None for a value no set can hold."""
    if hevy_type in NO_LOAD or weight_kg is None:
        return ZERO_KG
    return _rounded(weight_kg, CENT)


def _rpe(rpe: float | None) -> Decimal | None:
    """Rounded half up to 0.1; null outside 1 to 10, which `workout_sets` refuses."""
    rounded = None if rpe is None else _rounded(rpe, TENTH)
    if rounded is None or not MIN_RPE <= rounded <= MAX_RPE:
        return None
    return rounded


def _rounded(value: float, step: Decimal) -> Decimal | None:
    """`value` rounded half up to `step` from its shortest decimal form, so 82.499 is 82.50 and
    8.55 is 8.6; None for a value that is not finite or too large to round."""
    if not math.isfinite(value) or abs(value) >= TOO_LARGE:
        return None
    return Decimal(str(value)).quantize(step, rounding=ROUND_HALF_UP)


def _completed_at(workout: ImportedWorkout, slot: int, slots: int) -> datetime:
    """The end of slot `slot` (from 0) of `slots` equal slots from the start to the end (plan
    3.3). Every set of the workout has a slot, skipped ones too, so a set projected later moves no
    other. Whole microseconds: every run gives the same time."""
    span = (workout.ended_at - workout.started_at) // ONE_MICROSECOND
    return workout.started_at + timedelta(microseconds=span * (slot + 1) // slots)
