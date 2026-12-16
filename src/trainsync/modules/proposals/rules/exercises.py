"""The rules that answer one planned exercise with its own sessions (P9.5, ADR 0045). Pure.

`deload_end`: a deload was trained, its set comes back. `deload`: two sessions got harder, or both
missed the rep minimum. `stalled_lift`: three full sessions at one weight without a gain. And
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
from trainsync.modules.proposals.rules.exposures import Exposure, at_place, judged
from trainsync.modules.proposals.rules.past import (
    end_answered,
    place_declined,
    sets_off,
    swapped_out,
)
from trainsync.modules.proposals.rules.values import (
    Firing,
    PastProposal,
    Planned,
    Review,
    at_places,
)
from trainsync.modules.training.generator import DOSES, Role
from trainsync.modules.training.math import E1RM_MAX_REPS, e1rm
from trainsync.modules.training.models import LOWER_BODY, ProgramGoal, Progression
from trainsync.modules.training.program_diff import ExerciseSwapped
from trainsync.modules.training.program_snapshot import SnapshotExercise
from trainsync.modules.training.progression import deload_weight

HARD_RPE = 9
STALLED_SESSIONS = 3
# A stalled lift's rep range goes up by this, as long as it ends at 15 or below and no further than
# this past the generator's dose. No rule brings it down again.
MORE_REPS = 3
MAX_REPS = 15
MAX_REPS_PAST_DOSE = 3
# No rule gives a stalled lift its set back, so it keeps this many.
MIN_SETS = 3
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
    for past, fewer in sets_off(review, planned):
        if not _trained_since(review, planned, past) or end_answered(review, past.id, fewer):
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


def _trained_since(review: Review, planned: Planned, past: PastProposal) -> bool:
    decided_at = past.decided_at
    return decided_at is not None and any(
        exposure.started_at > decided_at for exposure in at_place(review, planned)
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
    to_kg = start_weight(deload_weight(latest.load, review.progression), exercise)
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
    """Another rep range with the weight for it, and one set less where more than three are
    planned; where the range cannot go up, another exercise of the same kind. Not for three reviews
    after the user's no to it here."""
    exercise = planned.exercise
    stalled = _stalled(exercise, _loaded(review, planned))
    if not stalled or place_declined(review, planned, StalledLiftReason):
        return None
    rep_max = exercise.rep_max + MORE_REPS
    action: Literal["reps", "swap"]
    if rep_max <= highest_range(review, planned):
        action, to_kg = "reps", start_weight(weight_for(rep_max, stalled[-1]), exercise)
        dose = _with(
            exercise,
            sets=exercise.sets - 1 if exercise.sets > MIN_SETS else exercise.sets,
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
        weight_kg=stalled[-1].load,
        reps=tuple(exposure.reps for exposure in stalled),
        action=action,
        to_kg=to_kg,
    )
    return at_places(review, reason, {planned.address: changed})


def _stalled(exercise: SnapshotExercise, exposures: Sequence[Exposure]) -> list[Exposure]:
    """The last three sessions with all the planned sets, if no session since the first of them, a
    shorter one included, had another weight, a better best set or more reps over the planned sets.
    Empty too when the latest session earned the progression's own next weight."""
    count = exercise.sets
    full = [n for n, e in enumerate(exposures) if len(e.sets) >= count][-STALLED_SESSIONS:]
    if len(full) < STALLED_SESSIONS or _reached(exposures[-1], count, exercise.rep_max):
        return []
    first, *later = exposures[full[0] :]
    if any(
        e.load != first.load or e.best > first.best or sum(e.reps[:count]) > sum(first.reps[:count])
        for e in later
    ):
        return []
    return [exposures[n] for n in full]


def _reached(exposure: Exposure, count: int, reps: int) -> bool:
    """All the planned sets, and every set with that many reps."""
    return len(exposure.sets) >= count and min(exposure.reps) >= reps


def highest_range(review: Review, planned: Planned) -> int:
    """The highest rep maximum a stall, or a draft, may lead to at this place."""
    return highest_for(review.content.goal, review.lifts[planned.exercise.exercise_id].role)


def highest_for(goal: ProgramGoal, role: Role | None) -> int:
    """Near the dose the generator gives the role for the goal, or a strength lift would end in
    sets of 12. An exercise without a movement pattern has no role. The two doses for compounds
    differ in their sets alone."""
    if role is None:
        return MAX_REPS
    _, compound, accessory = DOSES[goal]
    dose = accessory if role is Role.ACCESSORY else compound
    return min(MAX_REPS, dose.rep_max + MAX_REPS_PAST_DOSE)


def weight_for(rep_max: int, latest: Exposure) -> Decimal:
    """What the best set's e1RM gives for `rep_max` reps, in steps that plates make and never
    above the weight it was lifted with. Past 12 reps the e1RM is taken at 12."""
    weight_kg, reps = latest.best
    best = e1rm(weight_kg, min(reps, E1RM_MAX_REPS)) or Decimal(0)
    predicted = best / (1 + Decimal(rep_max) / 30)
    return _floor(min(predicted, weight_kg), PLATE_STEP)


def _variation(review: Review, planned: Planned, fired: Sequence[Firing]) -> int | None:
    """The first other exercise with the same movement pattern, equipment and primary muscle that
    no day of the program plans, no swap of the last three reviews took out and no other swap of
    this one brings in: days would swap with each other again and again."""
    lift = review.lifts[planned.exercise.exercise_id]
    if lift.movement_pattern is None:
        return None
    planned_now = {p.exercise.exercise_id for p in review.planned}
    brought_in = {
        change.after.exercise_id
        for firing in fired
        for change in firing.changes
        if isinstance(change, ExerciseSwapped)
    }
    excluded = planned_now | brought_in | swapped_out(review)
    kind = (lift.movement_pattern, lift.equipment, lift.primary_muscle)
    others = (
        other.id
        for other in review.lifts.values()
        if (other.movement_pattern, other.equipment, other.primary_muscle) == kind
        and other.id not in excluded
    )
    return min(others, default=None)


def overperformance(review: Review, planned: Planned, _fired: Sequence[Firing]) -> Firing | None:
    """Twice the progression's increment; not for three reviews after the user's no to it here."""
    exercise = planned.exercise
    last = _loaded(review, planned)[-2:]
    if len(last) < 2 or not all(
        _reached(e, exercise.sets, exercise.rep_max + REPS_PAST) for e in last
    ):
        return None
    if place_declined(review, planned, OverperformanceReason):
        return None
    load, rules = last[-1].load, review.progression
    lower_body = review.lifts[exercise.exercise_id].primary_muscle in LOWER_BODY
    increment = rules.lower_body_increment_kg if lower_body else rules.increment_kg
    to_kg = start_weight(_floor(load + BIGGER_STEP * increment, WEIGHT_STEP), exercise)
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


def start_weight(target: Decimal, exercise: SnapshotExercise) -> Decimal | None:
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
