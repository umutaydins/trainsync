"""Users with a food log, weights, a nutrition profile and a weight goal, for what reads or
decides a nutrition proposal through the database (P9.6). Invented values only."""

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, create_user
from tests.support.lifters import add_rows
from tests.support.proposals import SUNDAY
from tests.support.stats_data import Seeder
from trainsync.modules.body.models import MeasurementKind, MeasurementSource
from trainsync.modules.body.repository import BodyMeasurementRepository
from trainsync.modules.nutrition.models import NutritionProfile
from trainsync.modules.stats.models import Goal, GoalKind


def day(number: int) -> date:
    """Days are numbered as in `test_tdee.py`: day 1 is the 22nd of November 2026, and the Sunday
    of the review, the 13th of December, is day 22."""
    return SUNDAY + timedelta(days=number - 22)


async def add_eater(
    sessionmaker: async_sessionmaker[AsyncSession],
    email: str,
    zone: ZoneInfo,
    profile: NutritionProfile,
    kcal: Mapping[int, int],
    kg: Mapping[int, float],
    goal: Goal,
    weighed_at: Sequence[tuple[datetime, str]] = (),
) -> Account:
    """A user with a meal and a weight a day (at noon), weights at other hours, and a goal beside
    the ones that are not the active weight goal."""
    account = await create_user(sessionmaker, email, timezone=zone.key)
    async with sessionmaker.begin() as session:
        seeder = Seeder(session, account.id, zone=zone)
        for number, eaten in kcal.items():  # a food of 100 kcal per 100 g
            await seeder.meal(day(number), kcal_100g=100, grams=eaten)
        for number, value in kg.items():
            seeder.weight(day(number), value)
        for at, sample in weighed_at:
            await BodyMeasurementRepository(session, account.id).put_sample(
                MeasurementKind.WEIGHT, at, Decimal(sample), MeasurementSource.MANUAL
            )
        profile.user_id = account.id
        session.add(profile)
    ended = Goal(kind=GoalKind.WEIGHT.value, target=Decimal("66.60"), active=False)
    other = Goal(kind=GoalKind.BODY_FAT_PCT.value, target=Decimal("12.00"), active=True)
    for row in (ended, other, goal):  # one flush each, so their ids have this order
        row.user_id = account.id
        await add_rows(sessionmaker, row)
    return account
