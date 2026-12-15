"""The rules that answer one planned exercise with its own sessions (P9.5, ADR 0045). Pure.

`deload_end`: a deload was trained, its set comes back. `deload`: two sessions got harder, or both
missed the rep minimum. `stalled_lift`: three sessions at one weight without a gain. And
`overperformance`: two sessions far past the rep range.

The weight a rule proposes is the place's start weight, which a proposal makes the weight of the
next session there (ADR 0045). Which sessions count is `exposures.py`'s to say.
"""

from collections.abc import Sequence
from decimal import ROUND_FLOOR, Decimal
from statistics import mean
from typing import Literal

from trainsync.modules.proposals.changes import (
    DeloadEndReason,
    DeloadReason,
    OverperformanceReason,
    StalledLiftReason,
)
from trainsync.modules.proposals.models import ProposalStatus
from trainsync.modules.proposals.rules.exposures import Exposure, at_place, judged
from trainsync.modules.proposals.rules.values import (
    Firing,
    PastProposal,
    Planned,
    Review,
    at_places,
)
from trainsync.modules.training.math import E1RM_MAX_REPS, e1rm
from trainsync.modules.training.models import LOWER_BODY, Progression
from trainsync.modules.training.program_diff import ExerciseSwapped, SetsChanged
from trainsync.modules.training.program_snapshot import SnapshotExercise
from trainsync.modules.training.progression import deload_weight

HARD_RPE = 9
STALLED_SESSIONS = 3
# A stalled lift's rep range goes up by this, as long as it ends at 15 or below.
MORE_REPS = 3
MAX_REPS = 15
# Every working set this far past the rep maximum, in two sessions.
REPS_PAST = 2
BIGGER_STEP = 2  # increments
# Plates make steps of 1.25 kg; a start weight is a multiple of 0.25 up to 500 (`WeightIn`).
PLATE_STEP = Decimal("1.25")
WEIGHT_STEP = Decimal("0.25")
MAX_WEIGHT = Decimal(500)


def deload_end(review: Review, planned: Planned, _fired: Sequence[Firing]) -> Firing | None:
    """The set a deload of the last three reviews took, once the place was trained after the
    approval; not when the user changed the sets since, or has answered it before."""
    for past in review.past:
        fewer = _set_taken(past, planned)
        if (
            fewer is None
            or fewer.after != planned.exercise.sets
            or not _trained_since(review, planned, past)
            or _end_answered(review, past.id, fewer)
        ):
            continue
        reason = DeloadEndReason(
            rule="deload_end",
            atomic=False,
            exercise_id=fewer.exercise_id,
            proposal_id=past.id,
        )
        restored = _with(planned.exercise, sets=fewer.before)
        return at_places(review, reason, {planned.address: restored})
    return None


def _set_taken(past: PastProposal, planned: Planned) -> SetsChanged | None:
    """The change with which a deload of that proposal took a set here, if it was applied."""
    for index, change in enumerate(past.changes):
        if (
            index in past.applied
            and past.reasons[change.reason].rule == "deload"
            and isinstance(change.change, SetsChanged)
            and _is_at(change.change, planned)
        ):
            return change.change
    return None


def _is_at(change: SetsChanged, planned: Planned) -> bool:
    """The exercise and its day: its position may have moved since. A day that plans an exercise
    twice is judged by no rule here."""
    return (change.day_index, change.exercise_id) == (
        planned.address.day_index,
        planned.exercise.exercise_id,
    )


def _trained_since(review: Review, planned: Planned, past: PastProposal) -> bool:
    decided_at = past.decided_at
    return decided_at is not None and any(
        exposure.started_at > decided_at for exposure in at_place(review, planned)
    )


def _end_answered(review: Review, deload_id: int, fewer: SetsChanged) -> bool:
    """The user approved or rejected a proposal that gave this place its set back. An approval
    that left the change out is a no too; one that took it is done, whatever the sets are now."""
    return any(
        isinstance(reason := past.reasons[change.reason], DeloadEndReason)
        and reason.proposal_id == deload_id
        and isinstance(change.change, SetsChanged)
        and (change.change.day_index, change.change.exercise_id)
        == (fewer.day_index, fewer.exercise_id)
        for past in review.past
        if past.status in (ProposalStatus.APPROVED, ProposalStatus.REJECTED)
        for change in past.changes
    )


def deload(review: Review, planned: Planned, _fired: Sequence[Firing]) -> Firing | None:
    """The progression's own lighter weight, and one set less."""
    exercise = planned.exercise
    exposures = _loaded(review, planned)
    if len(exposures) < 2:
        return None
    earlier, latest = exposures[-2:]
    rated = [s.rpe for s in (*earlier.sets, *latest.sets) if s.rpe is not None]
    average = mean(rated) if rated else None
    both = None if earlier.e1rm is None or latest.e1rm is None else (earlier.e1rm, latest.e1rm)
    trigger: Literal["rpe", "missed_rep_min"]
    if both is not None and both[1] < both[0] and average is not None and average >= HARD_RPE:
        trigger = "rpe"
    elif min(earlier.reps) < exercise.rep_min and min(latest.reps) < exercise.rep_min:
        trigger = "missed_rep_min"
    else:
        return None
    to_kg = _start_weight(deload_weight(latest.load, review.progression), exercise)
    reason = DeloadReason(
        rule="deload",
        atomic=False,
        exercise_id=exercise.exercise_id,
        trigger=trigger,
        rep_min=exercise.rep_min,
        reps=(earlier.reps, latest.reps),
        e1rm_kg=both,
        average_rpe=None if average is None else round(float(average), 2),
        from_kg=latest.load,
        to_kg=to_kg,
    )
    lighter = _weighted(_with(exercise, sets=max(1, exercise.sets - 1)), to_kg)
    return at_places(review, reason, {planned.address: lighter})


def stalled_lift(review: Review, planned: Planned, fired: Sequence[Firing]) -> Firing | None:
    """Another rep range with the weight for it and one set less; where the range cannot go up,
    another exercise of the same kind."""
    exercise = planned.exercise
    last = _loaded(review, planned)[-STALLED_SESSIONS:]
    if len(last) < STALLED_SESSIONS or len({exposure.load for exposure in last}) > 1:
        return None
    first, *later = last
    if any(e.top_reps > first.top_reps or sum(e.reps) > sum(first.reps) for e in later):
        return None
    rep_max = exercise.rep_max + MORE_REPS
    action: Literal["reps", "swap"]
    if rep_max <= MAX_REPS:
        action, to_kg = "reps", _start_weight(_weight_for(rep_max, last[-1]), exercise)
        dose = _with(
            exercise,
            sets=max(1, exercise.sets - 1),
            rep_min=exercise.rep_min + MORE_REPS,
            rep_max=rep_max,
        )
        changed = _weighted(dose, to_kg)
    else:
        variation = _variation(review, planned, fired)
        if variation is None:
            return None
        action, to_kg = "swap", None
        changed = _with(exercise, exercise_id=variation, start_weight_kg=None)
    reason = StalledLiftReason(
        rule="stalled_lift",
        atomic=False,
        exercise_id=exercise.exercise_id,
        weight_kg=first.load,
        reps=tuple(exposure.reps for exposure in last),
        action=action,
        to_kg=to_kg,
    )
    return at_places(review, reason, {planned.address: changed})


def _weight_for(rep_max: int, latest: Exposure) -> Decimal:
    """What the best set's e1RM gives for `rep_max` reps, in steps that plates make and never
    above the weight it was lifted with. Past 12 reps the e1RM is taken at 12."""
    best = e1rm(latest.load, min(latest.top_reps, E1RM_MAX_REPS)) or Decimal(0)
    predicted = best / (1 + Decimal(rep_max) / 30)
    return _floor(min(predicted, latest.load), PLATE_STEP)


def _variation(review: Review, planned: Planned, fired: Sequence[Firing]) -> int | None:
    """The first other exercise with the same movement pattern, equipment and primary muscle that
    the day does not plan, nor gets by another swap of this review."""
    lift = review.lifts[planned.exercise.exercise_id]
    if lift.movement_pattern is None:
        return None
    day_index = planned.address.day_index
    there = {e.exercise_id for e in review.content.days[day_index].exercises} | {
        change.after.exercise_id
        for firing in fired
        for change in firing.changes
        if isinstance(change, ExerciseSwapped) and change.day_index == day_index
    }
    kind = (lift.movement_pattern, lift.equipment, lift.primary_muscle)
    others = (
        other.id
        for other in review.lifts.values()
        if (other.movement_pattern, other.equipment, other.primary_muscle) == kind
        and other.id not in there
    )
    return min(others, default=None)


def overperformance(review: Review, planned: Planned, _fired: Sequence[Firing]) -> Firing | None:
    """Twice the progression's increment."""
    exercise = planned.exercise
    last = _loaded(review, planned)[-2:]
    if len(last) < 2 or not all(
        len(e.sets) >= exercise.sets and min(e.reps) >= exercise.rep_max + REPS_PAST for e in last
    ):
        return None
    load, rules = last[-1].load, review.progression
    lower_body = review.lifts[exercise.exercise_id].primary_muscle in LOWER_BODY
    increment = rules.lower_body_increment_kg if lower_body else rules.increment_kg
    to_kg = _start_weight(_floor(load + BIGGER_STEP * increment, WEIGHT_STEP), exercise)
    if to_kg is None or not load < to_kg <= MAX_WEIGHT:
        return None
    reason = OverperformanceReason(
        rule="overperformance",
        atomic=False,
        exercise_id=exercise.exercise_id,
        rep_max=exercise.rep_max,
        reps=tuple(e.reps for e in last),
        from_kg=load,
        to_kg=to_kg,
    )
    return at_places(review, reason, {planned.address: _weighted(exercise, to_kg)})


def _loaded(review: Review, planned: Planned) -> list[Exposure]:
    """The sessions the load rules judge: none for an exercise whose weight the progression does
    not move, or that was last done without a weight."""
    if planned.exercise.progression is not Progression.DOUBLE:
        return []
    exposures = judged(review, planned)
    return exposures if exposures and exposures[-1].load > 0 else []


def _start_weight(target: Decimal, exercise: SnapshotExercise) -> Decimal | None:
    """The start weight that makes `target` the next session's weight. The stored one would be no
    change at all, so it goes one step lower then. None when none above 0 is left."""
    weight = target - PLATE_STEP if target == exercise.start_weight_kg else target
    return weight if weight > 0 else None


def _weighted(exercise: SnapshotExercise, to_kg: Decimal | None) -> SnapshotExercise:
    """With that start weight; None leaves the weight as it is."""
    return exercise if to_kg is None else _with(exercise, start_weight_kg=to_kg)


def _with(exercise: SnapshotExercise, **fields: object) -> SnapshotExercise:
    return exercise.model_copy(update=fields)


def _floor(weight: Decimal, step: Decimal) -> Decimal:
    return (weight / step).to_integral_value(rounding=ROUND_FLOOR) * step
