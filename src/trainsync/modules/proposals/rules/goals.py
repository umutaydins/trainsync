"""The rules that follow from the user's goals (P9.5, ADR 0045; goals: ADR 0042). Pure.

`template_switch`: a strength goal on a hypertrophy program. `goal_volume_cut`: strength falls fast
on the way to a lower weight. Each is silent for three reviews after it fired, whatever the user
answered: what it looks at is still there the next Sunday.
"""

from collections.abc import Sequence
from datetime import timedelta
from decimal import Decimal
from statistics import median

from trainsync.modules.proposals.changes import GoalVolumeCutReason, TemplateSwitchReason
from trainsync.modules.proposals.rules.exposures import of_exercise
from trainsync.modules.proposals.rules.values import Firing, Review, at_places, toward
from trainsync.modules.training.generator import DOSES, Dose, Role
from trainsync.modules.training.models import ProgramGoal
from trainsync.modules.training.program_snapshot import SnapshotExercise

# The median change of the compound lifts' best e1RM between the two halves of the 28 days.
FAST_FALL = Decimal("-0.05")
MIN_LIFTS = 2
HALF = timedelta(days=14)
# A planned exercise with fewer sets keeps them.
MIN_SETS_TO_CUT = 3


def template_switch(review: Review) -> Firing | None:
    """The goal becomes strength, and each exercise takes the generator's strength dose for its
    role in the day; one without a movement pattern has no role and keeps its dose."""
    goal, content = review.strength_goal, review.content
    if (
        goal is None
        or content.goal is not ProgramGoal.HYPERTROPHY
        or review.answered("template_switch")
    ):
        return None
    days = tuple(
        day.model_copy(update={"exercises": _for_strength(review, day.exercises)})
        for day in content.days
    )
    reason = TemplateSwitchReason(
        rule="template_switch", atomic=False, goal_id=goal.id, exercise_id=goal.exercise_id
    )
    target = content.model_copy(update={"goal": ProgramGoal.STRENGTH, "days": days})
    return toward(review, reason, target)


def _for_strength(
    review: Review, exercises: Sequence[SnapshotExercise]
) -> tuple[SnapshotExercise, ...]:
    first_compound, other_compound, accessory = DOSES[ProgramGoal.STRENGTH]
    switched: list[SnapshotExercise] = []
    compound = first_compound
    for exercise in exercises:
        role = review.lifts[exercise.exercise_id].role
        if role is Role.COMPOUND:
            switched.append(_dosed(exercise, compound))
            compound = other_compound
        elif role is Role.ACCESSORY:
            switched.append(_dosed(exercise, accessory))
        else:
            switched.append(exercise)
    return tuple(switched)


def _dosed(exercise: SnapshotExercise, dose: Dose) -> SnapshotExercise:
    return exercise.model_copy(
        update={
            "sets": dose.sets,
            "rep_min": dose.rep_min,
            "rep_max": dose.rep_max,
            "rest_seconds": dose.rest_seconds,
        }
    )


def goal_volume_cut(review: Review, fired: Sequence[Firing]) -> list[Firing]:
    """One set less wherever three or more are planned; the weights stay, and so does an exercise
    that a rule changes already."""
    goal, trend = review.weight_goal, review.trend_kg
    if (
        goal is None
        or trend is None
        or goal.target_kg >= trend
        or review.answered("goal_volume_cut")
    ):
        return []
    changes = _strength_changes(review)
    if len(changes) < MIN_LIFTS or median(changes) > FAST_FALL:
        return []
    taken = {address for firing in fired for address in firing.addresses}
    fewer = {
        p.address: p.exercise.model_copy(update={"sets": p.exercise.sets - 1})
        for p in review.planned
        if p.address not in taken and p.exercise.sets >= MIN_SETS_TO_CUT
    }
    reason = GoalVolumeCutReason(
        rule="goal_volume_cut",
        atomic=False,
        goal_id=goal.id,
        trend_kg=trend,
        target_kg=goal.target_kg,
        strength_change_pct=round(float(median(changes) * 100), 1),
    )
    firing = at_places(review, reason, fewer)
    return [] if firing is None else [firing]


def _strength_changes(review: Review) -> list[Decimal]:
    """Per planned compound lift with an e1RM above 0 in both halves: the change of its best e1RM
    from the first 14 days to the last 14, as a share."""
    middle = review.review_date - HALF
    changes = []
    for exercise_id in {p.exercise.exercise_id for p in review.planned}:
        if review.lifts[exercise_id].role is not Role.COMPOUND:
            continue
        best = {False: Decimal(0), True: Decimal(0)}  # since the middle?
        for exposure in of_exercise(review.finished, exercise_id):
            since = exposure.day > middle
            best[since] = max(best[since], exposure.e1rm or Decimal(0))
        if best[False] and best[True]:
            changes.append(best[True] / best[False] - 1)
    return changes
