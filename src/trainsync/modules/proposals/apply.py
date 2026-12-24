"""Typed changes applied to a program's content: the other direction of `program_diff.diff`
(P9.5, ADR 0045).

`apply(a, diff(a, b))` is `b`. A part of a diff applies too when its changes leave every exercise
at its place (a dose, a swap, the program's own fields, a day's name or schedule). Any other part
may give a content whose diff is not that part: the approval compares the two (`approval.py`).
"""

from collections.abc import Sequence

from trainsync.modules.training.program_diff import (
    DayAdded,
    DayRemoved,
    DayRenamed,
    DayRescheduled,
    DiffEntry,
    ExerciseAdded,
    ExerciseRemoved,
    ExercisesReordered,
    ExerciseSwapped,
    GoalChanged,
    ProgramRenamed,
    ProgressionChanged,
    RepsChanged,
    RestChanged,
    SetsChanged,
    WeeksChanged,
    WeightChanged,
)
from trainsync.modules.training.program_snapshot import (
    ProgramSnapshot,
    SnapshotDay,
    SnapshotExercise,
)


class NotApplicableError(Exception):
    """A change names a place, or an exercise, that the content does not have."""


def apply(content: ProgramSnapshot, changes: Sequence[DiffEntry]) -> ProgramSnapshot:
    """`content` with the changes made; they stand in the order of a diff."""
    fields: dict[str, object] = {}
    in_day: dict[int, list[DiffEntry]] = {}
    removed: set[int] = set()
    added: list[DayAdded] = []
    for change in changes:
        match change:
            case ProgramRenamed():
                fields["name"] = change.after
            case GoalChanged():
                fields["goal"] = change.after
            case WeeksChanged():
                fields["weeks"] = change.after
            case DayAdded():
                added.append(change)
            case DayRemoved():
                removed.add(change.day_index)
            case _:
                in_day.setdefault(change.day_index, []).append(change)
    if not (removed | in_day.keys()) <= set(range(len(content.days))):
        raise NotApplicableError("no such day")
    days = [
        _day(day, in_day.get(place, []))
        for place, day in enumerate(content.days)
        if place not in removed
    ]
    for new in added:
        if new.day_index != len(days):
            raise NotApplicableError("a day is added at the end")
        days.append(new.day)
    return content.model_copy(update={**fields, "days": tuple(days)})


def _day(day: SnapshotDay, changes: Sequence[DiffEntry]) -> SnapshotDay:
    """The day with its changes made: which exercises stand where, then the doses."""
    fields: dict[str, object] = {}
    left_out: list[int] = []
    put_in: list[tuple[int, SnapshotExercise]] = []
    order: tuple[int, ...] | None = None
    doses: list[tuple[int, dict[str, object]]] = []
    for change in changes:
        match change:
            case DayRenamed():
                fields["name"] = change.after
            case DayRescheduled():
                fields["weekday"] = change.after.weekday
                fields["start_time"] = change.after.start_time
            case ExerciseRemoved():
                left_out.append(change.exercise.exercise_id)
            case ExerciseSwapped():
                left_out.append(change.before.exercise_id)
                put_in.append((change.position, change.after))
            case ExerciseAdded():
                put_in.append((change.position, change.exercise))
            case ExercisesReordered():
                order = change.after
            case SetsChanged():
                doses.append((change.position, {"sets": change.after}))
            case RepsChanged():
                reps = change.after
                doses.append((change.position, {"rep_min": reps.rep_min, "rep_max": reps.rep_max}))
            case RestChanged():
                doses.append((change.position, {"rest_seconds": change.after}))
            case WeightChanged():
                doses.append((change.position, {"start_weight_kg": change.after}))
            case ProgressionChanged():
                doses.append((change.position, {"progression": change.after}))
    kept = _ordered(_without(day.exercises, left_out), order)
    exercises = _merged(kept, put_in)
    for position, dose in doses:
        if position >= len(exercises):
            raise NotApplicableError("no such place")
        exercises[position] = exercises[position].model_copy(update=dose)
    return day.model_copy(update={**fields, "exercises": tuple(exercises)})


def _without(
    exercises: Sequence[SnapshotExercise], left_out: Sequence[int]
) -> list[SnapshotExercise]:
    """A diff pairs an exercise planned twice by occurrence, the first with the first: what is
    left out of one side are its last occurrences."""
    kept = list(exercises)
    for exercise_id in left_out:
        places = [place for place, e in enumerate(kept) if e.exercise_id == exercise_id]
        if not places:
            raise NotApplicableError("no such exercise")
        del kept[places[-1]]
    return kept


def _ordered(
    kept: Sequence[SnapshotExercise], order: tuple[int, ...] | None
) -> list[SnapshotExercise]:
    """The kept exercises in the order of these ids, two of one exercise as they stood."""
    if order is None:
        return list(kept)
    if sorted(order) != sorted(e.exercise_id for e in kept):
        raise NotApplicableError("an order of other exercises")
    waiting: dict[int, list[SnapshotExercise]] = {}
    for exercise in kept:
        waiting.setdefault(exercise.exercise_id, []).append(exercise)
    return [waiting[exercise_id].pop(0) for exercise_id in order]


def _merged(
    kept: Sequence[SnapshotExercise], put_in: Sequence[tuple[int, SnapshotExercise]]
) -> list[SnapshotExercise]:
    """The exercises put in at their places, the kept ones filling the places between."""
    length = len(kept) + len(put_in)
    at = dict(put_in)
    if len(at) != len(put_in) or any(position >= length for position in at):
        raise NotApplicableError("no such place, or two exercises at one")
    rest = iter(kept)
    return [at[place] if place in at else next(rest) for place in range(length)]
