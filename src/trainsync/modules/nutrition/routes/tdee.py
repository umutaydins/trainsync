"""`/v1/nutrition/tdee`: the daily expenditure, estimated from the food log and the weights
(P9.6, ADR 0046)."""

from zoneinfo import ZoneInfo

from trainsync.core.deps import ClockDep, SessionmakerDep
from trainsync.core.errors import UNAUTHORIZED
from trainsync.core.localtime import local_today
from trainsync.modules.auth.dependencies import CurrentUser
from trainsync.modules.body.daily import ONE_DAY
from trainsync.modules.nutrition.routes.common import nutrition_router
from trainsync.modules.nutrition.schemas import TdeeOut
from trainsync.modules.nutrition.tdee import read_expenditure

router = nutrition_router()


@router.get(
    "/tdee",
    summary="Estimated daily expenditure",
    description=(
        "Estimates a day's energy expenditure from the food log and the daily weights: the mean "
        "intake of the logged days minus the slope of the weight times 7700 kcal per kg. It reads "
        "local days up to yesterday, in up to four windows of 14 to 21 days that end a week apart, "
        "and smooths them from the oldest on, each new one counting one third (ADR 0046). Where "
        "the data gives no estimate, `status` is `insufficient_data` and `gap` says what is "
        "missing; nothing is guessed, and a missing profile is an answer too. The expenditure of "
        "`/v1/nutrition/summary` is another estimate, from the profile and the activities."
    ),
    response_model=TdeeOut,
    responses={**UNAUTHORIZED},
)
async def get_tdee(
    principal: CurrentUser, sessionmaker: SessionmakerDep, clock: ClockDep
) -> TdeeOut:
    zone = ZoneInfo(principal.timezone)
    yesterday = local_today(clock, zone) - ONE_DAY
    async with sessionmaker() as session:
        found = await read_expenditure(session, principal.user_id, zone, yesterday)
    return TdeeOut.from_expenditure(found)
