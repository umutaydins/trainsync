"""P8.11: the weekly (Monday) and monthly (1st) progress digests, per user and time zone."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest
import respx
from prometheus_client import REGISTRY
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import make_settings
from tests.support.accounts import create_user
from tests.support.linked import link_chat
from tests.support.messages import NEUTRAL_EN as MSG
from tests.support.stats_data import Lift, Seeder
from tests.support.telegram import BOT_TOKEN, BOT_URL, TELEGRAM, ok, sent_messages
from trainsync.integrations.telegram.client import TelegramApi
from trainsync.modules.chat.repository import TelegramChatRepository
from trainsync.modules.coach.categories import Category
from trainsync.modules.coach.lines import SAVAGE_MAX
from trainsync.modules.coach.packs import messages_for
from trainsync.modules.coach.voice import build_voice
from trainsync.modules.notifications import digest
from trainsync.modules.notifications.digest import DigestDeps, run_digests
from trainsync.modules.stats.totals import StatsSummary
from trainsync.modules.users.settings import UserSettingsRepository

ISTANBUL, NEW_YORK = "Europe/Istanbul", "America/New_York"


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@dataclass(frozen=True)
class Users:
    istanbul: int
    new_york: int
    idle: int


async def _train(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> None:
    async with sessionmaker.begin() as session:
        seed = Seeder(session, user_id)
        await seed.workout(datetime(2026, 10, 21, 16, tzinfo=UTC), [Lift("bench-press", 5, 80)])
        await seed.workout(datetime(2026, 10, 14, 16, tzinfo=UTC), [Lift("bench-press", 5, 70)])


@pytest.fixture
async def users(sessionmaker: async_sessionmaker[AsyncSession]) -> Users:
    istanbul = await create_user(sessionmaker, "ist@example.com", timezone=ISTANBUL)
    new_york = await create_user(sessionmaker, "nyc@example.com", timezone=NEW_YORK)
    idle = await create_user(sessionmaker, "idle@example.com", timezone=ISTANBUL)
    for n, account in enumerate((istanbul, new_york, idle), start=1):
        await link_chat(sessionmaker, 1000 + n, account.id)
    await _train(sessionmaker, istanbul.id)
    await _train(sessionmaker, new_york.id)
    return Users(istanbul.id, new_york.id, idle.id)


@pytest.fixture
async def telegram() -> AsyncIterator[tuple[TelegramApi, respx.Route]]:
    async with httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=False) as mock:
            send = mock.post(f"{BOT_URL}/sendMessage").mock(return_value=ok({}))
            yield TelegramApi(http, SecretStr(BOT_TOKEN), base_url=TELEGRAM), send


async def _set(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, **changes: object
) -> None:
    async with sessionmaker.begin() as session:
        await UserSettingsRepository(session, user_id).update(
            changes, datetime(2026, 10, 25, tzinfo=UTC)
        )


def _metric(outcome: str) -> float:
    labels = {"channel": "telegram", "outcome": outcome}
    return REGISTRY.get_sample_value("notifications_total", labels) or 0.0


def _deps(
    sessionmaker: async_sessionmaker[AsyncSession], api: TelegramApi, clock: Clock, redis: Redis
) -> DigestDeps:
    settings = make_settings(quiet_hours="23:00-07:00")
    return DigestDeps(sessionmaker, api, clock, MSG, settings, redis)


async def test_monday_morning_sends_last_week_once_in_each_zone(
    sessionmaker: async_sessionmaker[AsyncSession],
    users: Users,
    telegram: tuple[TelegramApi, respx.Route],
    redis: Redis,
) -> None:
    api, send = telegram
    clock = Clock(datetime(2026, 10, 26, 6, 0, tzinfo=UTC))  # Mon 09:00 Istanbul, 02:00 NY
    deps = _deps(sessionmaker, api, clock, redis)
    outcomes = await run_digests(deps)
    assert outcomes == {users.istanbul: ["sent"], users.new_york: [], users.idle: ["empty"]}
    assert await run_digests(deps) == {
        users.istanbul: ["duplicate"],
        users.new_york: [],
        users.idle: ["duplicate"],
    }
    clock.now = datetime(2026, 10, 26, 13, 0, tzinfo=UTC)  # 09:00 in New York
    assert (await run_digests(deps))[users.new_york] == ["sent"]
    first, second = sent_messages(send)
    assert first["chat_id"] == 1001
    assert first["text"].startswith("Your week (19-25 Oct)")
    assert "Workouts 1 · sets 1 · 400 kg" in first["text"]
    assert second["chat_id"] == 1002


@pytest.mark.parametrize("to_idle", [True, False], ids=["it is somebody else's now", "nobody's"])
async def test_a_chat_that_is_not_the_user_s_any_more_gets_no_digest_of_theirs(
    sessionmaker: async_sessionmaker[AsyncSession],
    users: Users,
    telegram: tuple[TelegramApi, respx.Route],
    redis: Redis,
    to_idle: bool,
) -> None:
    """P9.9, J2: the tick reads its users once, and the message to Istanbul comes first. Nothing
    stays claimed, so the digest goes to the chat that New York links next."""
    api, send = telegram
    clock = Clock(datetime(2026, 10, 26, 13, 0, tzinfo=UTC))  # Mon 16:00 Istanbul, 09:00 NY

    async def changed(request: httpx.Request) -> httpx.Response:
        async with sessionmaker.begin() as session:
            chats = TelegramChatRepository(session)
            if to_idle:
                await chats.link(1002, users.idle, clock.now)
            else:
                await chats.unlink_user(users.new_york)
        return ok({})

    send.mock(side_effect=changed)
    deps = _deps(sessionmaker, api, clock, redis)
    before = _metric("digest_unlinked")
    outcomes = await run_digests(deps)
    assert (outcomes[users.istanbul], outcomes[users.new_york]) == (["sent"], ["unlinked"])
    assert [m["chat_id"] for m in sent_messages(send)] == [1001]
    assert _metric("digest_unlinked") == before + 1

    send.mock(side_effect=None, return_value=ok({}))
    await link_chat(sessionmaker, 1004, users.new_york)
    outcomes = await run_digests(deps)
    assert (outcomes[users.istanbul], outcomes[users.new_york]) == (["duplicate"], ["sent"])
    assert [m["chat_id"] for m in sent_messages(send)] == [1001, 1004]


async def test_a_chat_that_changes_while_the_digest_is_made_is_seen_too(
    sessionmaker: async_sessionmaker[AsyncSession],
    users: Users,
    telegram: tuple[TelegramApi, respx.Route],
    redis: Redis,
) -> None:
    """Its user took another one, and the old one went to somebody else."""
    api, send = telegram
    real = digest.summary_of

    async def meanwhile(*args: Any) -> StatsSummary:
        summary = await real(*args)
        await link_chat(sessionmaker, 1004, users.istanbul)
        await link_chat(sessionmaker, 1001, users.idle)
        return summary

    clock = Clock(datetime(2026, 10, 26, 6, 0, tzinfo=UTC))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(digest, "summary_of", meanwhile)
        outcomes = await run_digests(_deps(sessionmaker, api, clock, redis))
    assert outcomes[users.istanbul] == ["sent"]
    assert [m["chat_id"] for m in sent_messages(send)] == [1004]


async def test_quiet_hours_hold_the_digest_and_the_first_sends_the_month(
    sessionmaker: async_sessionmaker[AsyncSession],
    users: Users,
    telegram: tuple[TelegramApi, respx.Route],
    redis: Redis,
) -> None:
    api, send = telegram
    await _set(sessionmaker, users.istanbul, quiet_hours="08:00-10:00")
    clock = Clock(datetime(2026, 11, 1, 6, 0, tzinfo=UTC))  # Sun 1 Nov, 09:00 Istanbul
    deps = _deps(sessionmaker, api, clock, redis)
    assert (await run_digests(deps))[users.istanbul] == ["quiet"]
    clock.now = datetime(2026, 11, 1, 7, 30, tzinfo=UTC)  # 10:30, quiet hours over
    assert (await run_digests(deps))[users.istanbul] == ["sent"]
    (message,) = [m for m in sent_messages(send) if m["chat_id"] == 1001]
    assert message["text"].startswith("Your month (1-31 Oct)")
    assert date(2026, 11, 1).weekday() == 6  # a Sunday: no weekly digest owed


@pytest.mark.parametrize("sick", [False, True], ids=["no sick day", "a sick day"])
async def test_max_profanity_stays_away_from_a_week_with_a_sick_day(
    sessionmaker: async_sessionmaker[AsyncSession],
    users: Users,
    telegram: tuple[TelegramApi, respx.Route],
    redis: Redis,
    sick: bool,
) -> None:
    """ADR 0048: one opener above Monday's message, and none above a week of illness, also where
    the training went up."""
    api, send = telegram
    if sick:
        async with sessionmaker.begin() as session:
            Seeder(session, users.istanbul).checkin(date(2026, 10, 22), "sick_or_injured")
    settings = make_settings(
        bot_tone="hardcore", bot_intensity="savage", bot_profanity="max", quiet_hours="23:00-07:00"
    )
    msg = messages_for(settings)
    clock = Clock(datetime(2026, 10, 26, 6, 0, tzinfo=UTC))
    voice = build_voice(settings, redis, msg)
    deps = DigestDeps(sessionmaker, api, clock, msg, settings, redis, voice)
    assert (await run_digests(deps))[users.istanbul] == ["sent"]
    (message,) = sent_messages(send)
    lines = message["text"].splitlines()
    assert (lines[0] in SAVAGE_MAX["en"][Category.MAX_OPENER]) is not sick
    assert lines[0 if sick else 1] == "Your week (19-25 Oct)"


async def test_off_for_a_user_who_switched_it_off(
    sessionmaker: async_sessionmaker[AsyncSession],
    users: Users,
    telegram: tuple[TelegramApi, respx.Route],
    redis: Redis,
) -> None:
    api, _ = telegram
    await _set(sessionmaker, users.istanbul, stats_digest_enabled=False)
    deps = _deps(sessionmaker, api, Clock(datetime(2026, 10, 26, 6, 0, tzinfo=UTC)), redis)
    assert (await run_digests(deps))[users.istanbul] == ["disabled"]
