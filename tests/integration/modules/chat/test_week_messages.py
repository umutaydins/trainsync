"""P9.9, ADR 0048: `/progress` and Monday's digest say what the API answers the same user for the
same week, number by number.

Two users (ADR 0035) whose days are not UTC's, with other numbers throughout:

- Alice, in Auckland (UTC+13): her week of Monday the 14th of December 2026 begins on Sunday at
  11:00 UTC. A goal of every kind, one more than a message shows, and one that has ended.
- Bob, in Los Angeles (UTC-8): his begins on Monday at 08:00 UTC. A goal for the scale, and one for
  a value he last measured six weeks ago.
"""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from tests.support.accounts import API_KEY, Account, create_user, signed_in
from tests.support.factories import create_athlete
from tests.support.lifters import BENCH, SQUAT, add_rows
from tests.support.linked import link_chat
from tests.support.messages import NEUTRAL_EN as MSG
from tests.support.stats_data import Lift, Seeder
from tests.support.telegram import (
    BOT_TOKEN,
    BOT_URL,
    TELEGRAM,
    message_update,
    ok,
    sent_messages,
)
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.entrypoints.bot.dispatcher import Commands, Dispatcher
from trainsync.integrations.telegram.client import TelegramApi, Update
from trainsync.modules.auth.service import Principal
from trainsync.modules.body.models import MeasurementKind, MeasurementSource
from trainsync.modules.body.repository import BodyMeasurementRepository
from trainsync.modules.chat.links import ChatLinks
from trainsync.modules.chat.read_api import ReadApi
from trainsync.modules.notifications import digest
from trainsync.modules.notifications.digest import DigestDeps, run_digests
from trainsync.modules.stats.goal_schemas import GoalProgressOut
from trainsync.modules.stats.models import Goal, GoalKind

type Sessions = async_sessionmaker[AsyncSession]
type Body = dict[str, Any]

AUCKLAND, LOS_ANGELES = ZoneInfo("Pacific/Auckland"), ZoneInfo("America/Los_Angeles")
THURSDAY = datetime(2026, 12, 16, 20, tzinfo=UTC)  # 09:00 in Auckland; Wednesday noon for Bob
MONDAY = date(2026, 12, 14)
NEXT_MONDAY = MONDAY + timedelta(weeks=1)
GOAL_SET = datetime(2026, 12, 2, 12, tzinfo=UTC)


@dataclass
class World:
    sessionmaker: Sessions
    redis: Redis
    settings: Settings
    app: FastAPI
    api_http: httpx.AsyncClient
    telegram: TelegramApi
    send: respx.Route
    alice: Account
    bob: Account
    now: datetime = THURSDAY

    async def progress(self, chat: int) -> str:
        """What the bot answers to `/progress` in this chat."""
        api = ReadApi(self.api_http, "http://api", SecretStr(API_KEY))
        links = ChatLinks(api, lambda: self.now, ttl_s=60)
        bot = Dispatcher(self.telegram, Commands(api, lambda: self.now, MSG), links, MSG)
        await bot.handle(Update.model_validate(message_update(1, chat, "/progress")))
        body = sent_messages(self.send)[-1]
        assert body["chat_id"] == chat
        text: str = body["text"]
        return text

    async def digests(self) -> dict[int, list[str]]:
        deps = DigestDeps(
            self.sessionmaker, self.telegram, lambda: self.now, MSG, self.settings, self.redis
        )
        return await run_digests(deps)

    async def answers(self, who: Account, period: str) -> Body:
        """The same week from the API, asked as the user."""
        async with signed_in(self.app, who) as api:

            async def get(path: str) -> Body:
                response = await api.get(path)
                assert response.status_code == 200, response.text
                body: Body = response.json()
                return body

            goals = (await get("/v1/goals?active=true"))["items"]
            return {
                "summary": await get(f"/v1/stats/summary?period={period}"),
                "trend": await get("/v1/body/trend"),
                "goals": [
                    (goal["exercise_id"], await get(f"/v1/goals/{goal['id']}/progress"))
                    for goal in goals
                ],
            }


async def _measure(seed: Seeder, kind: MeasurementKind, at: datetime, value: str) -> None:
    await BodyMeasurementRepository(seed.session, seed.user_id).put_sample(
        kind, at, Decimal(value), MeasurementSource.MANUAL
    )


async def _seed_alice(sessionmaker: Sessions, who: Account) -> None:
    athlete = await create_athlete(sessionmaker, strava_id=501, user_id=who.id)
    async with sessionmaker.begin() as session:
        seed = Seeder(session, who.id, athlete, AUCKLAND)
        # Her Monday at 01:00, which is Sunday in UTC.
        seed.activity(datetime(2026, 12, 13, 12, tzinfo=UTC), distance_m=8_400, moving_s=2_460)
        seed.activity(datetime(2026, 12, 14, 18, tzinfo=UTC), distance_m=5_300, moving_s=1_560)
        seed.activity(
            datetime(2026, 12, 15, 18, tzinfo=UTC), sport="Ride", distance_m=31_200, moving_s=4_500
        )
        # The week before, on its first days, so that a running week is compared with them too.
        seed.activity(datetime(2026, 12, 7, 18, tzinfo=UTC), distance_m=11_000, moving_s=3_300)
        seed.activity(
            datetime(2026, 12, 8, 18, tzinfo=UTC), sport="Ride", distance_m=20_000, moving_s=3_000
        )
        days = await seed.program(
            datetime(2026, 11, 1, tzinfo=UTC),
            [(weekday, [("bench-press", 3), ("back-squat", 4)]) for weekday in (0, 1, 3)],
        )
        bench, squat = Lift("bench-press", 6, 80), Lift("back-squat", 5, 102.5)
        for day, at, lifts in (
            (0, datetime(2026, 12, 14, 5, tzinfo=UTC), [bench, bench, squat]),
            (1, datetime(2026, 12, 15, 5, tzinfo=UTC), [squat, squat, squat, squat]),
            (0, datetime(2026, 12, 8, 5, tzinfo=UTC), [bench, bench, bench]),
        ):
            await seed.workout(at, lifts, program_day_id=days[day])
        for number, kcal in ((0, 2_210), (1, 2_395), (-7, 2_700)):
            await seed.meal(MONDAY + timedelta(days=number), kcal_100g=kcal)
        seed.target(2_290)
        for number, kg in ((-30, 70.4), (-9, 69.3), (-5, 69.1), (0, 68.2), (2, 68.4)):
            seed.weight(MONDAY + timedelta(days=number), kg)
        # An evening among the noons (J4): her Sunday at 21:00 is Sunday in UTC too, while each noon
        # is the day before there. A trend by UTC's days has another last week.
        evening = datetime(2026, 12, 13, 21, tzinfo=AUCKLAND)
        await _measure(seed, MeasurementKind.WEIGHT, evening, "72.00")
        await _measure(
            seed, MeasurementKind.BODY_FAT_PCT, datetime(2026, 12, 1, tzinfo=UTC), "24.60"
        )
        await _measure(
            seed, MeasurementKind.BODY_FAT_PCT, datetime(2026, 12, 14, tzinfo=UTC), "23.10"
        )
    await _goal(sessionmaker, who, GoalKind.WEIGHT, "67.00", None, active=False)
    for kind, target, exercise in (
        (GoalKind.WEIGHT, "64.50", None),
        (GoalKind.BODY_FAT_PCT, "21.00", None),
        (GoalKind.E1RM, "110.00", BENCH),
        (GoalKind.WEEKLY_VOLUME, "9000.00", None),
        (GoalKind.RUNNING_KM, "26.00", None),
        (GoalKind.E1RM, "140.00", SQUAT),
    ):
        await _goal(sessionmaker, who, kind, target, exercise)


async def _seed_bob(sessionmaker: Sessions, who: Account) -> None:
    athlete = await create_athlete(sessionmaker, strava_id=502, user_id=who.id)
    async with sessionmaker.begin() as session:
        seed = Seeder(session, who.id, athlete, LOS_ANGELES)
        # His Sunday at 21:00, which is Monday in UTC: not of this week.
        seed.activity(datetime(2026, 12, 14, 5, tzinfo=UTC), distance_m=9_900, moving_s=2_900)
        seed.activity(datetime(2026, 12, 15, 1, tzinfo=UTC), distance_m=6_100, moving_s=2_040)
        seed.activity(
            datetime(2026, 12, 16, 1, tzinfo=UTC), sport="Walk", distance_m=3_700, moving_s=2_640
        )
        # Four days without a weekday: three of them are counted up to a Wednesday.
        days = await seed.program(
            datetime(2026, 11, 1, tzinfo=UTC), [(None, [("bench-press", 5)]) for _ in range(4)]
        )
        lifts = [Lift("bench-press", 8, 60)] * 5
        await seed.workout(datetime(2026, 12, 15, 2, tzinfo=UTC), lifts, program_day_id=days[0])
        await seed.meal(MONDAY, kcal_100g=3_120)
        for number, kg in ((-3, 91.5), (1, 92.7)):
            seed.weight(MONDAY + timedelta(days=number), kg)
        await _measure(
            seed, MeasurementKind.BODY_FAT_PCT, datetime(2026, 11, 2, tzinfo=UTC), "17.20"
        )
    await _goal(sessionmaker, who, GoalKind.BODY_FAT_PCT, "14.00", None)
    await _goal(sessionmaker, who, GoalKind.WEIGHT, "96.00", None)


async def _goal(
    sessionmaker: Sessions,
    who: Account,
    kind: GoalKind,
    target: str,
    exercise: int | None,
    *,
    active: bool = True,
) -> None:
    goal = Goal(user_id=who.id, kind=kind.value, target=Decimal(target), exercise_id=exercise)
    goal.active = active
    goal.created_at = GOAL_SET
    await add_rows(sessionmaker, goal)


@pytest.fixture
async def world(
    sessionmaker: Sessions, redis: Redis, integration_settings: Settings
) -> AsyncIterator[World]:
    alice = await create_user(sessionmaker, "alice@example.com", timezone=AUCKLAND.key)
    bob = await create_user(sessionmaker, "bob@example.com", timezone=LOS_ANGELES.key)
    await _seed_alice(sessionmaker, alice)
    await _seed_bob(sessionmaker, bob)
    for chat, who in ((1001, alice), (1002, bob)):
        await link_chat(sessionmaker, chat, who.id)
    app = create_app(integration_settings)
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(LifespanManager(app))
        api_http = await stack.enter_async_context(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app))
        )
        telegram_http = await stack.enter_async_context(httpx.AsyncClient())
        telegram = TelegramApi(telegram_http, SecretStr(BOT_TOKEN), base_url=TELEGRAM)
        mock = stack.enter_context(respx.mock(assert_all_called=False))
        send = mock.post(f"{BOT_URL}/sendMessage").mock(return_value=ok({}))
        made = World(
            sessionmaker, redis, integration_settings, app, api_http, telegram, send, alice, bob
        )
        app.state.clock = lambda: made.now
        yield made


# ---------------------------------------------------------------- the API's answers as lines

NAMES = {BENCH: "Bench Press", SQUAT: "Back Squat"}


def moved(number: Body) -> str:
    percent = number["change_pct"]
    if percent is None:
        return ""
    return " =" if percent == 0 else f" {'▲' if percent > 0 else '▼'}{abs(percent):.0f}%"


def expected(answers: Body, title: str, *, so_far: bool) -> list[str]:
    """Every line of the message, written from the fields of the answers and nothing else."""
    stats, scale = answers["summary"], answers["trend"]
    endurance, strength, days = stats["endurance"], stats["strength"], stats["consistency"]
    totals = endurance["totals"]
    (run,) = [group for group in endurance["by_group"] if group["group"] == "run"]
    hours, minutes = divmod(int(totals["moving_time_s"]["value"]) // 60, 60)
    plan, food = strength["adherence"], stats["nutrition"]
    until, change = ", up to today" if so_far else "", scale["change_7d_kg"]
    lines = [
        title,
        f"🏃 {totals['count']['value']:.0f} activities · "
        f"{totals['distance_m']['value'] / 1000:.1f} km · {hours}h {minutes:02d}m"
        f"{moved(totals['moving_time_s'])}",
        f"👟 Running: {run['distance_m']['value'] / 1000:.1f} km{moved(run['distance_m'])}",
        f"🏋️ Workouts {strength['sessions']['value']:.0f} · sets {strength['sets']['value']:.0f} "
        f"· {strength['tonnage_kg']['value']:,.0f} kg{moved(strength['tonnage_kg'])}",
        f"🗓️ By your program as it is now{until}: {plan['done_sessions']} done, "
        f"{plan['planned_sessions']} planned",
        f"🏆 New records: {strength['pr_count']['value']:.0f}",
        f"📅 Active days {days['active_days']['value']:.0f} · "
        f"streak {days['training_streak_weeks']} wk",
        "",
        "Scale, food and goals",
        f"⚖️ Scale trend {scale['latest']['trend_kg']:g} kg"
        + ("" if change is None else f", {change:+g} kg in 7 days"),
        f"🍽️ {food['avg_kcal']['value']:.0f} kcal a day"
        + (f" (target now {food['kcal_target']})" if food["kcal_target"] else ""),
    ]
    return lines


def goal_line(exercise_id: int | None, goal: Body) -> str:
    name, unit = {
        "weight": ("Scale trend", " kg"),
        "body_fat_pct": ("BF trend", "%"),
        "e1rm": (f"{NAMES.get(exercise_id or 0)}, estimated 1RM", " kg"),
        "weekly_volume": ("Volume, last full week", " kg"),
        "running_km": ("Running, last full week", " km"),
    }[goal["kind"]]
    form = ",.0f" if goal["kind"] == "weekly_volume" else "g"
    current, target = (f"{goal[key]:{form}}{unit}" for key in ("current", "target"))
    if goal["status"] == "achieved":
        return f"🎯 {name}: {current}, goal of {target} reached"
    share = goal["progress_pct"]
    part = "" if share is None or share < 0 else f", {int(share)}% of the way"
    return f"🎯 {name}: {current} → {target}{part}"


def in_two_fields(answers: Body) -> list[float]:
    """The numbers that stand in two fields a line could take them from: with none, a line from the
    wrong field cannot look right."""
    stats, scale = answers["summary"], answers["trend"]
    strength, totals = stats["strength"], stats["endurance"]["totals"]
    (run,) = [g for g in stats["endurance"]["by_group"] if g["group"] == "run"]
    plan, both = strength["adherence"], ("value", "previous")
    groups: list[list[float | None]] = [
        [
            *(totals[key][when] for key in ("distance_m", "moving_time_s") for when in both),
            *(run["distance_m"][when] for when in both),
            *(strength["tonnage_kg"][when] for when in both),
            *(stats["nutrition"]["avg_kcal"][when] for when in both),
            stats["nutrition"]["kcal_target"],
        ],
        [strength["sets"]["value"], plan["planned_sets"], strength["reps"]["value"]],
        [plan["planned_sessions"], plan["done_sessions"]],
        [scale["latest"]["trend_kg"], scale["latest"]["weight_kg"]],
        [scale["change_7d_kg"], scale["change_28d_kg"]],
        *([goal[key] for key in ("start", "current", "target")] for _, goal in answers["goals"]),
    ]
    found = [[n for n in group if n is not None] for group in groups]
    return [n for group in found for n in set(group) if group.count(n) > 1]


# ---------------------------------------------------------------- the two messages


async def test_progress_says_what_the_api_answers_for_this_week(world: World) -> None:
    answers = await world.answers(world.alice, "week")
    assert in_two_fields(answers) == []
    goals = [goal_line(*goal) for goal in answers["goals"]]
    assert len(goals) == 6
    assert (await world.progress(1001)).splitlines() == [
        *expected(answers, "This week (14-17 Dec)", so_far=True),
        *goals[:5],
        "… and more goals: 1",
    ]


async def test_progress_of_another_user_is_theirs(world: World) -> None:
    """Bob's goal for a value of six weeks ago is left out: the API carries it forward."""
    answers = await world.answers(world.bob, "week")
    (_, stale), (none, goal) = answers["goals"]
    assert (stale["kind"], stale["current"], stale["points"]) == ("body_fat_pct", 17.2, [])
    assert answers["summary"]["strength"]["adherence"]["planned_sessions"] == 3
    assert (await world.progress(1002)).splitlines() == [
        *expected(answers, "This week (14-16 Dec)", so_far=True),
        goal_line(none, goal),
    ]


async def test_a_lift_s_goal_that_was_set_before_its_first_set_is_reached_once_passed(
    world: World, sessionmaker: Sessions
) -> None:
    """J3: such a goal has no start. The API's status stays what it was, a way down."""
    carol = await create_user(sessionmaker, "carol@example.com", timezone=AUCKLAND.key)
    await link_chat(sessionmaker, 1003, carol.id)
    async with sessionmaker.begin() as session:
        seed = Seeder(session, carol.id)
        for day in (14, 15):
            at = datetime(2026, 12, day, 5, tzinfo=UTC)
            await seed.workout(at, [Lift("bench-press", 5, 100), Lift("back-squat", 5, 100)])
    for target, exercise in (("100.00", BENCH), ("120.00", SQUAT)):
        await _goal(sessionmaker, carol, GoalKind.E1RM, target, exercise)
    passed, ahead = (goal for _, goal in (await world.answers(carol, "week"))["goals"])
    assert (passed["start"], passed["current"], passed["status"]) == (None, 116.67, "ok")
    assert (ahead["start"], ahead["current"], ahead["status"]) == (None, 116.67, "ok")
    assert [t for t in (await world.progress(1003)).splitlines() if t.startswith("🎯")] == [
        "🎯 Bench Press, estimated 1RM: 116.67 kg, goal of 100 kg reached",
        "🎯 Back Squat, estimated 1RM: 116.67 kg → 120 kg",
    ]


async def test_monday_s_message_says_what_the_api_answers_for_the_last_week(
    world: World,
) -> None:
    """Each at nine on their own Monday."""
    for who, chat, zone in ((world.alice, 1001, AUCKLAND), (world.bob, 1002, LOS_ANGELES)):
        world.now = datetime(2026, 12, 21, 9, tzinfo=zone).astimezone(UTC)
        answers = await world.answers(who, "last_week")
        assert (await world.digests())[who.id] == ["sent"]
        (body,) = [b for b in sent_messages(world.send) if b["chat_id"] == chat]
        shown = [goal_line(*goal) for goal in answers["goals"] if goal[1]["points"]]
        more = ["… and more goals: 1"] if who is world.alice else []
        assert body["text"].splitlines() == [
            *expected(answers, "Your week (14-20 Dec)", so_far=False),
            *shown[:5],
            *more,
        ]
        if who is world.alice:
            assert in_two_fields(answers) == []


async def test_the_month_s_digest_keeps_its_form(world: World) -> None:
    """Without the plan, the scale and the goals, which Alice has; its target is today's too."""
    world.now = datetime(2027, 1, 1, 9, tzinfo=AUCKLAND).astimezone(UTC)  # a Friday
    assert (await world.digests())[world.alice.id] == ["sent"]
    (body,) = sent_messages(world.send)
    lines = body["text"].splitlines()
    assert lines[0] == "Your month (1-31 Dec)"
    assert [line.partition(" ")[0] for line in lines[1:]] == ["🏃", "🏋️", "🏆", "📅", "🍽️"]
    assert lines[-1].endswith(" kcal a day (target now 2290)")


async def test_a_goal_that_fails_takes_no_message_away(
    world: World, sessionmaker: Sessions
) -> None:
    """Neither the rest of the user's own, nor the next user's."""
    carol = await create_user(sessionmaker, "carol@example.com", timezone=AUCKLAND.key)
    await link_chat(sessionmaker, 1003, carol.id)
    async with sessionmaker.begin() as session:
        Seeder(session, carol.id).checkin(MONDAY, "rest")
    world.now = datetime(2026, 12, 21, 9, tzinfo=AUCKLAND).astimezone(UTC)
    asked = digest.progress_of

    async def failing(
        session: AsyncSession, principal: Principal, settings: Settings, at: datetime, goal: Goal
    ) -> GoalProgressOut:
        if goal.kind == GoalKind.WEIGHT.value:
            raise OverflowError("date value out of range")
        return await asked(session, principal, settings, at, goal)

    with pytest.MonkeyPatch.context() as patch, capture_logs() as logs:
        patch.setattr(digest, "progress_of", failing)
        assert await world.digests() == {
            world.alice.id: ["sent"],
            world.bob.id: [],
            carol.id: ["sent"],
        }
    of_alice, _ = (body["text"].splitlines() for body in sent_messages(world.send))
    assert [line.split(":")[0] for line in of_alice if line.startswith("🎯")] == [
        "🎯 BF trend",
        "🎯 Bench Press, estimated 1RM",
        "🎯 Volume, last full week",
        "🎯 Running, last full week",
        "🎯 Back Squat, estimated 1RM",
    ]
    (line,) = [entry for entry in logs if entry["event"] == "digest_goal_failed"]
    assert line.pop("goal_id")
    assert line == {
        "event": "digest_goal_failed",
        "log_level": "error",
        "user_id": world.alice.id,
        "error": "OverflowError",
    }


async def test_a_week_of_weights_alone_is_no_news(world: World, sessionmaker: Sessions) -> None:
    """Nobody is written to about the scale alone, also with a goal for it."""
    carol = await create_user(sessionmaker, "carol@example.com", timezone="UTC")
    await link_chat(sessionmaker, 1003, carol.id)
    async with sessionmaker.begin() as session:
        seed = Seeder(session, carol.id)
        for number in range(7):
            seed.weight(MONDAY + timedelta(days=number), 70 + number / 10)
    await _goal(sessionmaker, carol, GoalKind.WEIGHT, "68.00", None)
    world.now = datetime(2026, 12, 21, 9, tzinfo=UTC)
    assert (await world.digests())[carol.id] == ["empty"]
    assert not [b for b in sent_messages(world.send) if b["chat_id"] == 1003]
