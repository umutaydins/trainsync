"""P9.9, D10, D11 and D15: an approval on Sunday evening changes the program and the calorie target
that Monday's message counts the last week against. The way a user goes: the two weekly reviews, the
two messages, the approvals through the API, and the digest of the next morning.

Alice and Bob did the same in the same two weeks: a program of four days, one of them trained in the
first week and two in the second, 2500 kcal a day with a target of 2400, and 80 kg toward 75. Alice
approves both proposals, Bob neither.
"""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx
from asgi_lifespan import LifespanManager
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, signed_in
from tests.support.eaters import add_eater
from tests.support.hevy_links import NoQueue
from tests.support.lifters import WRITTEN, add_program, date_versions
from tests.support.linked import link_chat
from tests.support.messages import NEUTRAL_EN as MSG
from tests.support.proposals import SUNDAY
from tests.support.reviews import ID, ex, program
from tests.support.stats_data import Lift, Seeder
from tests.support.telegram import BOT_TOKEN, BOT_URL, TELEGRAM, ok, sent_messages
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.integrations.telegram.client import TelegramApi
from trainsync.modules.notifications.digest import DigestDeps, run_digests
from trainsync.modules.notifications.proposals import run_proposals
from trainsync.modules.nutrition.models import NutritionProfile
from trainsync.modules.proposals.tasks import (
    PROPOSALS_CTX_KEY,
    ProposalDeps,
    review_nutrition,
    review_program,
)
from trainsync.modules.stats.models import Goal, GoalKind
from trainsync.modules.training.models import Program

type Sessions = async_sessionmaker[AsyncSession]

D = Decimal
ISTANBUL = ZoneInfo("Europe/Istanbul")
MONDAY = SUNDAY + timedelta(days=1)
FIRST = SUNDAY - timedelta(days=13)  # the Monday of the first of the two weeks


def local(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), ISTANBUL).astimezone(UTC)


async def _user(sessionmaker: Sessions, email: str, chat: int) -> Account:
    days = range(-20, 22)  # up to the Saturday, as `tests/support/eaters.py` numbers them
    account = await add_eater(
        sessionmaker,
        email,
        ISTANBUL,
        NutritionProfile(
            sex="male",
            birth_year=1991,
            height_cm=D("180.0"),
            activity_baseline="light",
            kcal_target=2400,
            protein_target_g=130,
        ),
        dict.fromkeys(days, 2500),
        dict.fromkeys(days, 80.0),
        Goal(kind=GoalKind.WEIGHT.value, target=D("75.00"), active=True, created_at=WRITTEN),
    )
    lower = [ex(ID["back-squat"], 3, 5, 8, 60), ex(ID["deadlift"], 3, 5, 8, 80)]
    upper = [ex(ID["bench-press"], 3, 5, 8, 50), ex(ID["barbell-row"], 3, 5, 8, 50)]
    async with sessionmaker.begin() as session:
        made, planned = await add_program(session, account.id, program(lower, upper, lower, upper))
        seed = Seeder(session, account.id, zone=ISTANBUL)
        # The first day in the first week; the second and the fourth in the second.
        for number, place, lift in ((1, 0, "back-squat"), (8, 1, "bench-press")):
            at = local(FIRST + timedelta(days=number), 19)
            await seed.workout(at, [Lift(lift, 6, 50)] * 3, program_day_id=planned[place])
        at = local(FIRST + timedelta(days=10), 19)
        await seed.workout(at, [Lift("bench-press", 6, 50)] * 3, program_day_id=planned[3])
        for number in (3, 12):  # each week has a check-in, so the rule may judge it
            seed.checkin(FIRST + timedelta(days=number), "skipped")
        # The statistics count from the day the program was made; a row's default is today's.
        await session.execute(update(Program).where(Program.id == made).values(created_at=WRITTEN))
    await date_versions(sessionmaker, made, WRITTEN)
    await link_chat(sessionmaker, chat, account.id)
    return account


@pytest.mark.parametrize("approved", [True, False], ids=["approved", "left to wait"])
async def test_monday_s_message_after_sunday_s_approvals(
    sessionmaker: Sessions, redis: Redis, integration_settings: Settings, approved: bool
) -> None:
    alice = await _user(sessionmaker, "alice@example.com", 1001)
    bob = await _user(sessionmaker, "bob@example.com", 1002)
    now = local(SUNDAY, 20, 37)
    reviews = ProposalDeps(sessionmaker, integration_settings, lambda: now, NoQueue())
    for who in (alice, bob):
        assert await review_program({PROPOSALS_CTX_KEY: reviews}, who.id, SUNDAY) == "proposed"
        assert await review_nutrition({PROPOSALS_CTX_KEY: reviews}, who.id, SUNDAY) == "proposed"

    app = create_app(integration_settings)
    app.state.clock = lambda: now
    async with LifespanManager(app), httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=False) as mock:
            send = mock.post(f"{BOT_URL}/sendMessage").mock(return_value=ok({}))

            def texts(chat: int) -> list[str]:
                return [m["text"] for m in sent_messages(send) if m["chat_id"] == chat]

            telegram = TelegramApi(http, SecretStr(BOT_TOKEN), base_url=TELEGRAM)
            deps = DigestDeps(sessionmaker, telegram, lambda: now, MSG, integration_settings, redis)
            now = local(SUNDAY, 20, 40)
            assert await run_proposals(deps) == {a.id: ["sent", "sent"] for a in (alice, bob)}
            for_program, for_targets = texts(1001)
            assert "with 3 days a week instead of 4" in for_program
            assert "Calories a day: 2400 kcal → 2250 kcal" in for_targets

            now = local(SUNDAY, 21)
            async with signed_in(app, alice) as api:
                waiting = (await api.get("/v1/proposals?status=pending")).json()["items"]
                assert len(waiting) == 2
                for proposal in waiting if approved else ():
                    answer = await api.post(f"/v1/proposals/{proposal['id']}/approve", json={})
                    assert answer.status_code == 200, answer.text

            now = local(MONDAY, 9)
            assert await run_digests(deps) == {a.id: ["sent"] for a in (alice, bob)}
            async with signed_in(app, alice) as api:
                stats: dict[str, Any] = (await api.get("/v1/stats/summary?period=last_week")).json()

    of_alice, of_bob = texts(1001)[-1].splitlines(), texts(1002)[-1].splitlines()
    # Two of the week's four; the day that went took its session with it.
    unchanged = "🗓️ By your program as it is now: 2 done, 4 planned"
    changed = "🗓️ By your program as it is now: 1 done, 3 planned"
    plan = stats["strength"]["adherence"]
    assert (plan["done_sessions"], plan["planned_sessions"]) == ((1, 3) if approved else (2, 4))
    assert (changed if approved else unchanged) in of_alice
    assert unchanged in of_bob
    # What was eaten in that week, beside the target of today.
    assert f"🍽️ 2500 kcal a day (target now {2250 if approved else 2400})" in of_alice
    assert "🍽️ 2500 kcal a day (target now 2400)" in of_bob
    assert of_alice[0] == of_bob[0] == "Your week (7-13 Dec)"
    assert "🏋️ Workouts 2 · sets 6 · 1,800 kg ▲100%" in of_alice
