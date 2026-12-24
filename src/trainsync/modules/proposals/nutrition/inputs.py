"""What a weekly nutrition review reads of one user (P9.6, ADR 0046): the one place where the values
of `targets.py` come from the database. Every read is the user's (ADR 0035), and nothing is locked.

The estimate, the trend weight and the logged days end on the day before the Sunday, which is over,
so they are the numbers of `GET /v1/nutrition/tdee`. Only the latest weight counts the Sunday's, as
the BMR of the profile does. Days are local days of the user's (`zone`).
"""

from collections.abc import Sequence
from datetime import date, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.body.models import MeasurementKind
from trainsync.modules.body.repository import BodyMeasurementRepository
from trainsync.modules.body.trend import ema, trend_on
from trainsync.modules.nutrition.energy import tenth
from trainsync.modules.nutrition.expenditure import logged_day_kcal
from trainsync.modules.nutrition.models import Sex
from trainsync.modules.nutrition.repository import NutritionRepository
from trainsync.modules.nutrition.summary import daily_intake
from trainsync.modules.nutrition.tdee import read_expenditure
from trainsync.modules.proposals.models import Proposal
from trainsync.modules.proposals.nutrition.changes import stored_targets
from trainsync.modules.proposals.nutrition.targets import REST, Answer, TargetReview, WeightGoal
from trainsync.modules.proposals.repository import ProposalRepository
from trainsync.modules.proposals.rules.past import ANSWERED
from trainsync.modules.stats.goals import GoalRepository
from trainsync.modules.stats.models import Goal, GoalKind
from trainsync.modules.stats.periods import local_today

DAY, WEEK = timedelta(days=1), timedelta(weeks=1)


class Missing(StrEnum):
    """What a user lacks for a review of their targets."""

    NO_PROFILE = "no_profile"
    NO_GOAL = "no_goal"
    INSUFFICIENT_DATA = "insufficient_data"


async def active_weight_goal(session: AsyncSession, user_id: int) -> Goal | None:
    """The goal that calories are proposed toward; `uq_goals_active_kind` allows a user one."""
    goals = await GoalRepository(session, user_id).list(active=True)
    return next((goal for goal in goals if goal.kind == GoalKind.WEIGHT), None)


async def read_targets(
    session: AsyncSession, user_id: int, review_date: date, zone: ZoneInfo
) -> TargetReview | Missing:
    """The user as of a Sunday, or what is missing: a nutrition profile, an active weight goal, or
    an estimate of what they burn."""
    nutrition = NutritionRepository(session, user_id)
    profile = await nutrition.profile()
    if profile is None:
        return Missing.NO_PROFILE
    goal = await active_weight_goal(session, user_id)
    if goal is None:
        return Missing.NO_GOAL

    yesterday = review_date - DAY
    found = await read_expenditure(session, user_id, zone, yesterday)
    tdee, trend, bmr = found.estimate.tdee, found.trend, found.bmr
    mean_intake = found.estimate.windows[0].mean_intake if found.estimate.windows else None
    if tdee is None or trend is None or bmr is None or mean_intake is None:
        return Missing.INSUFFICIENT_DATA

    weights = await BodyMeasurementRepository(session, user_id).daily(
        MeasurementKind.WEIGHT, zone, end=review_date
    )
    intake = await daily_intake(nutrition, review_date - WEEK, yesterday)
    past = await ProposalRepository(session, user_id).nutrition_since(review_date - REST)
    return TargetReview(
        review_date=review_date,
        sex=Sex(profile.sex),
        birth_year=profile.birth_year,
        height_cm=profile.height_cm,
        kcal_target=profile.kcal_target,
        protein_target_g=profile.protein_target_g,
        goal=WeightGoal(
            id=goal.id,
            target_kg=goal.target,
            target_date=goal.target_date,
            # As `GET /v1/goals/{goal_id}/progress` computes a goal's start.
            start_kg=trend_on(ema(weights), local_today(goal.created_at, zone)),
        ),
        trend_kg=trend,
        latest_kg=weights[-1].value,
        tdee_kcal=tdee,
        mean_intake_kcal=tenth(mean_intake),
        logged_days=sum(eaten.kcal >= logged_day_kcal(bmr) for eaten in intake.values()),
        answers=_answers(past),
    )


def _answers(past: Sequence[Proposal]) -> tuple[Answer, ...]:
    """Every change the user decided on; a proposal that expired or still waits says nothing."""
    return tuple(
        Answer(row.review_date, target.change.type, index in (row.applied_changes or ()))
        for row in past
        if row.status in ANSWERED
        for index, target in enumerate(stored_targets(row.payload))
    )
