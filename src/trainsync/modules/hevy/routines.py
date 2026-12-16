"""A program day as a Hevy routine (P9.17 spec, item 3; ADR 0040, "Routine push"). Pure.

A routine is the day's name as its title, in the program's folder, with trainsync's note, and the
day's exercises in place order: each with its Hevy template, its rest, and `sets` copies of one
`normal` set with the rep range (plain `reps` when both ends are equal) and the weight suggested
for the next session, left out when there is none: the one `GET
/v1/training/programs/active/next-day` shows, the progression's (ADR 0018) or a proposal's (ADR
0045). An exercise without a template is left out and named. No warm-up set, superset or exercise
note (out of the spec's scope).

A routine is written again only when its day's hash changed (plan 2.2 of docs/log/P9.17-brief.md):
the SHA-256 of its canonical JSON, exactly the body `HevyClient` sends without the
`{"routine": ...}` wrapper. The program's name, its version and the time are not in it. An
exercise left out joins the hash as the template the push would create for it (A34), so a day
whose template create Hevy refused is tried again only when the day changes, a rename of that
exercise included; a day that leaves nothing out has the hash of its body alone.
"""

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from trainsync.integrations.hevy.models import (
    NewExerciseTemplate,
    RepRange,
    RoutineDraft,
    RoutineDraftExercise,
    RoutineDraftSet,
)
from trainsync.modules.training.workout_schemas import PlannedExercise


@dataclass(frozen=True, slots=True)
class RoutineExercise:
    """A planned exercise as a routine needs it; `template_id` None: no Hevy template."""

    exercise_id: int
    template_id: str | None
    sets: int
    rep_min: int
    rep_max: int
    rest_seconds: int
    weight_kg: Decimal | None  # the suggestion's


@dataclass(frozen=True, slots=True)
class RoutineDay:
    program_day_id: int
    title: str  # the day's name
    exercises: tuple[RoutineExercise, ...]  # in place order


@dataclass(frozen=True, slots=True)
class RoutinePayload:
    draft: RoutineDraft
    left_out: tuple[int, ...]  # exercise ids without a template, in place order


def routine_exercise(planned: PlannedExercise, template_id: str | None) -> RoutineExercise:
    """A planned exercise with its suggestion (`training.workout_detail.planned_exercises`)."""
    return RoutineExercise(
        exercise_id=planned.exercise.id,
        template_id=template_id,
        sets=planned.sets,
        rep_min=planned.rep_min,
        rep_max=planned.rep_max,
        rest_seconds=planned.rest_seconds,
        weight_kg=planned.suggestion.weight_kg,
    )


def routine_payload(day: RoutineDay, folder_id: int | None, note: str) -> RoutinePayload:
    """The routine to send for `day`, and the exercises it leaves out for want of a template."""
    exercises: list[RoutineDraftExercise] = []
    left_out: list[int] = []
    for exercise in day.exercises:
        if exercise.template_id is None:
            left_out.append(exercise.exercise_id)
            continue
        exercises.append(
            RoutineDraftExercise(
                exercise_template_id=exercise.template_id,
                rest_seconds=exercise.rest_seconds,
                sets=[_set(exercise) for _ in range(exercise.sets)],
            )
        )
    draft = RoutineDraft(title=day.title, folder_id=folder_id, notes=note, exercises=exercises)
    return RoutinePayload(draft, tuple(left_out))


def _set(exercise: RoutineExercise) -> RoutineDraftSet:
    weight = None if exercise.weight_kg is None else float(exercise.weight_kg)
    if exercise.rep_min < exercise.rep_max:
        span = RepRange(start=exercise.rep_min, end=exercise.rep_max)
        return RoutineDraftSet(type="normal", weight_kg=weight, rep_range=span)
    return RoutineDraftSet(type="normal", weight_kg=weight, reps=exercise.rep_min)


def payload_hash(draft: RoutineDraft, left_out: Sequence[NewExerciseTemplate] = ()) -> bytes:
    """SHA-256 of the routine's canonical JSON: the body as sent, keys sorted, no spaces; with the
    templates of the exercises it leaves out, in place order, under `left_out`."""
    body = draft.model_dump(mode="json", exclude_none=True)
    if left_out:
        body["left_out"] = [t.model_dump(mode="json", exclude_none=True) for t in left_out]
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).digest()
