"""What the expenditure estimate of `expenditure.py` reads of one user (ADR 0046): the profile, the
daily weights and the food log, by local day. Every read is the user's (ADR 0035).
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.body.daily import DailyValue
from trainsync.modules.body.keys import round_value
from trainsync.modules.body.models import MeasurementKind
from trainsync.modules.body.repository import BodyMeasurementRepository
from trainsync.modules.body.trend import ema, trend_on
from trainsync.modules.nutrition.expenditure import LOG_DAYS, Estimate, TdeeGap, estimate
from trainsync.modules.nutrition.repository import NutritionRepository
from trainsync.modules.nutrition.summary import daily_intake, estimate_bmr


@dataclass(frozen=True, slots=True)
class Expenditure:
    as_of: date
    trend: Decimal | None  # the trend weight on `as_of`, to 0.01 kg
    bmr: Decimal | None  # on `as_of`, with that trend weight
    estimate: Estimate


async def read_expenditure(
    session: AsyncSession, user_id: int, zone: ZoneInfo, as_of: date
) -> Expenditure:
    """The estimate as of the end of `as_of`, a local day of the user's that is over. Nothing after
    it counts, so the same data gives the same answer on any later day."""
    weights = await BodyMeasurementRepository(session, user_id).daily(
        MeasurementKind.WEIGHT, zone, end=as_of
    )
    latest = trend_on(ema(weights), as_of)
    trend = None if latest is None else round_value(latest)
    nutrition = NutritionRepository(session, user_id)
    weight = None if trend is None else DailyValue(as_of, trend)
    found = estimate_bmr(await nutrition.profile(), weight, as_of)
    if found.bmr is None:  # `EstimateGap` holds the same two codes
        return Expenditure(as_of, trend, None, Estimate(None, TdeeGap(str(found.gap)), ()))
    first_day = as_of - timedelta(days=LOG_DAYS - 1)
    intake = await daily_intake(nutrition, first_day, as_of)
    kcal = {day: eaten.kcal for day, eaten in intake.items()}
    return Expenditure(as_of, trend, found.bmr, estimate(kcal, weights, found.bmr, as_of))
