"""Daily nutrition and energy-balance summaries from the database (ADR 0019).

Days are UTC calendar days, like the rest of the read API: an activity belongs to the day of its
UTC `start_date`, a food log to the `date` the client sent.
"""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.activities.models import Activity
from trainsync.modules.activities.reads import ActivityFilter, ReadRepository
from trainsync.modules.body.daily import DailyValue
from trainsync.modules.body.models import MeasurementKind
from trainsync.modules.body.repository import BodyMeasurementRepository
from trainsync.modules.nutrition.energy import (
    ActivityEnergy,
    Balance,
    Intake,
    IntakeEntry,
    activity_kcal,
    age_on,
    balance,
    baseline_kcal,
    bmr_mifflin_st_jeor,
    intake,
)
from trainsync.modules.nutrition.models import ActivityBaseline, NutritionProfile, Sex
from trainsync.modules.nutrition.repository import NutritionRepository


class EstimateGap(StrEnum):
    """Why BMR and the everyday baseline could not be estimated for a day."""

    NO_PROFILE = "no_profile"
    NO_BODY_WEIGHT = "no_body_weight"


@dataclass(frozen=True, slots=True)
class Bmr:
    bmr: Decimal | None
    weight: DailyValue | None
    gap: EstimateGap | None


@dataclass(frozen=True, slots=True)
class DayEnergy:
    day: date
    intake: Intake
    profile: NutritionProfile | None
    bmr: Bmr
    baseline_kcal: Decimal | None
    activities: list[tuple[Activity, ActivityEnergy]]
    balance: Balance


def days(start: date, end: date) -> Iterator[date]:
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def utc_midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def estimate_bmr(profile: NutritionProfile | None, weight: DailyValue | None, day: date) -> Bmr:
    """BMR for `day` from the profile and the given body weight, or the reason it is missing."""
    if profile is None:
        return Bmr(None, weight, EstimateGap.NO_PROFILE)
    if weight is None:
        return Bmr(None, None, EstimateGap.NO_BODY_WEIGHT)
    bmr = bmr_mifflin_st_jeor(
        Sex(profile.sex), weight.value, profile.height_cm, age_on(profile.birth_year, day)
    )
    return Bmr(bmr, weight, None)


async def latest_weight(
    session: AsyncSession, user_id: int, zone: ZoneInfo, day: date
) -> DailyValue | None:
    """The latest daily weight on or before `day`; the weight's days are the user's local days
    (`zone`), as the user wrote them."""
    weights = BodyMeasurementRepository(session, user_id)
    return await weights.latest_daily(MeasurementKind.WEIGHT, zone, on_or_before=day)


async def daily_intake(repo: NutritionRepository, start: date, end: date) -> dict[date, Intake]:
    """The intake of each day in `start`..`end` (inclusive) that has entries."""
    entries: dict[date, list[IntakeEntry]] = defaultdict(list)
    for log, _ in await repo.log_entries(start, end):
        # The values snapshotted at log time, not the food's current ones.
        entries[log.date].append(
            IntakeEntry(
                log.grams,
                log.kcal_100g,
                log.protein_100g,
                log.carbs_100g,
                log.fat_100g,
                log.sugars_100g,
                log.food_group,
                log.nova_group,
            )
        )
    return {day: intake(of_day) for day, of_day in entries.items()}


async def energy_days(
    session: AsyncSession, user_id: int, zone: ZoneInfo, start: date, end: date
) -> list[DayEnergy]:
    """One `DayEnergy` per UTC day in `start`..`end` (inclusive), zero-filled. A day's weight is
    the latest daily weight on or before it, read in the user's zone (`latest_weight`)."""
    repo = NutritionRepository(session, user_id)
    profile = await repo.profile()

    intakes = await daily_intake(repo, start, end)

    athlete_ids = await ReadRepository(session, user_id).active_athlete_ids()
    activity_filter = ActivityFilter(
        athlete_ids, utc_midnight(start), utc_midnight(end + timedelta(days=1))
    )
    activities: dict[date, list[tuple[Activity, ActivityEnergy]]] = defaultdict(list)
    for activity in await repo.activities(activity_filter):
        energy = activity_kcal(activity.sport_type, activity.raw)
        activities[activity.start_date.astimezone(UTC).date()].append((activity, energy))

    metrics = BodyMeasurementRepository(session, user_id)
    weights = {v.day: v for v in await metrics.daily(MeasurementKind.WEIGHT, zone, start, end)}
    weight = await latest_weight(session, user_id, zone, start)

    result = []
    for day in days(start, end):
        weight = weights.get(day, weight)
        day_intake = intakes.get(day, intake([]))
        bmr = estimate_bmr(profile, weight, day)
        baseline = (
            baseline_kcal(bmr.bmr, ActivityBaseline(profile.activity_baseline))
            if bmr.bmr is not None and profile is not None
            else None
        )
        day_activities = activities.get(day, [])
        day_balance = balance(day_intake.kcal, baseline, [e for _, e in day_activities])
        result.append(
            DayEnergy(day, day_intake, profile, bmr, baseline, day_activities, day_balance)
        )
    return result
