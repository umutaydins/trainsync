"""Whether a proposal of calorie and protein targets still stands, or is too old, or what it was
computed from has changed since (P9.6, ADR 0046). An approval asks it under its locks
(`proposals/approval.py`), and the answers of `/v1/proposals` show it as `stale`.
"""

from datetime import date, timedelta

from trainsync.modules.nutrition.energy import age_on, bmr_mifflin_st_jeor
from trainsync.modules.nutrition.models import NutritionProfile, Sex
from trainsync.modules.proposals.models import Proposal
from trainsync.modules.proposals.nutrition.changes import (
    EnergyTargetReason,
    NutritionReason,
    stored_target_reasons,
    stored_targets,
)
from trainsync.modules.proposals.nutrition.targets import MAYBE_UNDER_18, protein_weight
from trainsync.modules.stats.models import Goal

# After its Sunday. The next Sunday's review expires what still waits; where none ran, the day after
# it is the end.
TOO_OLD = timedelta(days=8)


def is_stale(
    proposal: Proposal, profile: NutritionProfile | None, goal: Goal | None, today: date
) -> bool:
    """`profile` and `goal` are the user's nutrition profile and active weight goal as they are now,
    `today` is the day in their time zone.

    A proposal is stale as a whole: eight days after its Sunday; when the user could get none any
    more, for lack of a profile or a weight goal or because they may be under 18; when a target it
    replaces is another one by now; or when the goal or the profile would give a reason other
    numbers. Weights and the food log are no part of this: they move every day, and the next review
    reads them.
    """
    if (
        today >= proposal.review_date + TOO_OLD
        or profile is None
        or goal is None
        # The age of the review's year, here and for the BMR: else one that waits over New Year
        # would change by itself.
        or age_on(profile.birth_year, proposal.review_date) <= MAYBE_UNDER_18
    ):
        return True
    present = {
        "kcal_target_changed": profile.kcal_target,
        "protein_target_changed": profile.protein_target_g,
    }
    return any(
        target.change.before != present[target.change.type]
        for target in stored_targets(proposal.payload)
    ) or any(
        _moved(reason, proposal.review_date, profile, goal)
        for reason in stored_target_reasons(proposal.reasons)
    )


def _moved(
    reason: NutritionReason, review_date: date, profile: NutritionProfile, goal: Goal
) -> bool:
    """The weight goal is another one, or the sex, the birth year or the height gives the weight of
    the reason another BMR; for the protein, the height gives it another weight."""
    if not isinstance(reason, EnergyTargetReason):
        return protein_weight(reason.trend_kg, profile.height_cm) != reason.weight_kg
    if (goal.id, goal.target, goal.target_date) != (
        reason.goal_id,
        reason.goal_kg,
        reason.goal_date,
    ):
        return True
    age = age_on(profile.birth_year, review_date)
    bmr = bmr_mifflin_st_jeor(Sex(profile.sex), reason.weight_kg, profile.height_cm, age)
    return bmr != reason.bmr_kcal
