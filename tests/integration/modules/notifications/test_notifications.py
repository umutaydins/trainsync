"""P5.6: new-activity notifications: one message per live `create`, none for history.

fake_strava delivers webhooks into the in-process API; `drain` plays the worker for webhook
events (with the real enqueue into Redis), `run_like_arq` plays it for notification jobs.
Telegram is respx.

P9.15 (spec item 7, A13 of docs/log/P9.15-brief.md): an activity that a Hevy workout stands for
(the one it links to, or the one the match job would give it now, before that job ran) is not
announced: the Hevy summary is the message of that session. When Strava arrives first there is no
Hevy workout yet, so both messages are sent.
"""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

import httpx
import pytest
import respx
import structlog
from arq.connections import ArqRedis
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from prometheus_client import REGISTRY
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_strava.app import create_app as create_fake_strava
from fake_strava.clock import FakeClock
from fake_strava.config import FakeStravaConfig
from fake_strava.state import FakeStravaState
from tests.support import fake_webhooks
from tests.support.accounts import Account, create_user
from tests.support.factories import create_athlete, strava_activity
from tests.support.fake_webhooks import activity_event
from tests.support.hevy_connections import connect_hevy
from tests.support.hevy_workouts import hevy_workout_json
from tests.support.linked import link_chat
from tests.support.notify import (
    CHAT_ID,
    notification_rows,
    queued_notify_jobs,
    run_like_arq,
    telegram_notify_deps,
)
from tests.support.strava import fake_backed_client
from tests.support.telegram import BOT_URL, error, ok, sent_messages
from trainsync.core.clock import utc_now
from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import enqueue_new_activity_notification
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.integrations.hevy.models import Workout as HevyWorkout
from trainsync.integrations.notifier import NullNotifier
from trainsync.integrations.strava.budget import UnlimitedBudget
from trainsync.modules.activities.models import Activity
from trainsync.modules.activities.repository import ActivityRepository
from trainsync.modules.hevy.apply import apply_updated
from trainsync.modules.hevy.match import match_activities
from trainsync.modules.notifications.hevy_summary import send_hevy_summary
from trainsync.modules.notifications.models import Notification
from trainsync.modules.notifications.tasks import NOTIFY_MAX_TRIES, send_new_activity
from trainsync.modules.strava.models import Athlete
from trainsync.modules.sync.backfill import run_backfill
from trainsync.modules.sync.context import SyncDeps
from trainsync.modules.sync.models import WebhookEvent
from trainsync.modules.sync.webhooks import WebhookDeps, process_event
from trainsync.modules.training.models import Workout

TARGET = "http://api/webhooks/strava"
SUBSCRIPTION = 999


@pytest.fixture(autouse=True)
async def _owner_chat(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    """New-activity messages go to the owner's linked chat (ADR 0036)."""
    await link_chat(sessionmaker, CHAT_ID)


@pytest.fixture
async def api_app(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(integration_settings)
    async with LifespanManager(app):
        yield app


@pytest.fixture
def fake_strava_config() -> FakeStravaConfig:
    return FakeStravaConfig(
        seed_activities=1000,
        webhook_subscription_id=SUBSCRIPTION,
        rate_limit_15min=100_000,
        rate_limit_daily=1_000_000,
    )


@pytest.fixture
def fake_strava_app(
    api_app: FastAPI, fake_strava_config: FakeStravaConfig, fake_clock: FakeClock
) -> FastAPI:
    return create_fake_strava(fake_strava_config, fake_clock, httpx.ASGITransport(app=api_app))


@pytest.fixture
def pool(api_app: FastAPI) -> ArqRedis:
    arq_pool: ArqRedis = api_app.state.job_queue.pool
    return arq_pool


@pytest.fixture
async def telegram_http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


@pytest.fixture
def telegram() -> AsyncIterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as router:
        yield router


@pytest.fixture
def send(telegram: respx.MockRouter) -> respx.Route:
    return telegram.post(f"{BOT_URL}/sendMessage", name="send").mock(return_value=ok({}))


@pytest.fixture
async def webhook_deps(
    sessionmaker: async_sessionmaker[AsyncSession],
    fake_strava: FakeStravaState,
    fake_strava_client: httpx.AsyncClient,
    fake_strava_token: dict[str, Any],
    integration_settings: Settings,
    pool: ArqRedis,
) -> WebhookDeps:
    await create_athlete(sessionmaker, fake_strava.default_athlete_id)
    strava = fake_backed_client(
        fake_strava_client, integration_settings, fake_strava_token["access_token"]
    )
    return WebhookDeps(
        sessionmaker,
        strava,
        utc_now,
        on_new_activity=partial(enqueue_new_activity_notification, pool),
    )


async def drain(deps: WebhookDeps) -> list[str]:
    async with deps.sessionmaker() as session:
        ids = (
            await session.scalars(
                select(WebhookEvent.id)
                .where(WebhookEvent.status == "pending")
                .order_by(WebhookEvent.id)
            )
        ).all()
    return [(await process_event(deps, event_id)).status for event_id in ids]


def create_event(fake: FakeStravaState, activity_id: int, offset: int = 0) -> Any:
    return activity_event(
        activity_id,
        "create",
        owner_id=fake.default_athlete_id,
        subscription_id=SUBSCRIPTION,
        event_time=1_760_000_000 + offset,
    )


async def test_duplicate_webhook_delivery_sends_one_notification(
    webhook_deps: WebhookDeps,
    fake_strava: FakeStravaState,
    fake_strava_client: httpx.AsyncClient,
    pool: ArqRedis,
    sessionmaker: async_sessionmaker[AsyncSession],
    telegram_http: httpx.AsyncClient,
    send: respx.Route,
) -> None:
    new = fake_strava.apply_change(
        "create", athlete_id=None, activity_id=None, fields={"name": "Lunch Run"}
    )
    assert new is not None
    # The same event delivered 4 times, then a second `create` for the same activity with a
    # different event_time (a distinct event as far as the dedup key goes).
    event = create_event(fake_strava, new.id)
    await fake_webhooks.fire(fake_strava_client, TARGET, [event], mode="duplicate", duplicates=4)
    await fake_webhooks.fire(fake_strava_client, TARGET, [create_event(fake_strava, new.id, 5)])
    assert await drain(webhook_deps) == ["upserted", "upserted"]

    # Both create events enqueue, but the job id makes it one job.
    assert await queued_notify_jobs(pool) == [(f"notify:{new.id}", new.id)]

    deps = telegram_notify_deps(sessionmaker, telegram_http)
    assert await send_new_activity(deps, new.id) == "sent"
    # Even if the job ran again (re-enqueued after arq dropped its result), no second message.
    assert await send_new_activity(deps, new.id) == "duplicate"

    [message] = sent_messages(send)
    assert message["chat_id"] == CHAT_ID
    assert message["text"].splitlines()[:2] == ["New activity", "🏃 Lunch Run"]
    assert message["text"].endswith(f"https://dash.test/activities/{new.id}")
    assert await notification_rows(sessionmaker) == 1


async def test_backfill_of_1000_activities_sends_no_notification(
    webhook_deps: WebhookDeps,
    fake_strava: FakeStravaState,
    fake_strava_client: httpx.AsyncClient,
    pool: ArqRedis,
    sessionmaker: async_sessionmaker[AsyncSession],
    integration_settings: Settings,
    fake_strava_token: dict[str, Any],
    send: respx.Route,
) -> None:
    async with sessionmaker() as session:
        athlete_id = (await session.scalars(select(Athlete.id))).one()
    strava = fake_backed_client(
        fake_strava_client, integration_settings, fake_strava_token["access_token"]
    )
    outcome = await run_backfill(
        SyncDeps(sessionmaker, strava, UnlimitedBudget(), utc_now), athlete_id
    )
    assert outcome.status == "succeeded"
    async with sessionmaker() as session:
        assert await session.scalar(select(func.count()).select_from(Activity)) == 1000

    # Edits of history through webhooks are not news either.
    some_id = next(iter(fake_strava.activities))
    update = activity_event(
        some_id,
        "update",
        owner_id=fake_strava.default_athlete_id,
        subscription_id=SUBSCRIPTION,
        event_time=1_760_000_100,
        updates={"title": "Renamed"},
    )
    await fake_webhooks.fire(fake_strava_client, TARGET, [update])
    assert await drain(webhook_deps) == ["upserted"]

    assert await queued_notify_jobs(pool) == []
    assert await notification_rows(sessionmaker) == 0
    assert send.call_count == 0


async def test_failed_send_releases_the_claim_and_gives_up_after_max_tries(
    sessionmaker: async_sessionmaker[AsyncSession],
    telegram_http: httpx.AsyncClient,
    telegram: respx.MockRouter,
) -> None:
    athlete_id = await create_athlete(sessionmaker)
    async with sessionmaker.begin() as session:
        await ActivityRepository(session).upsert_many(athlete_id, [strava_activity(7)])
    route = telegram.post(f"{BOT_URL}/sendMessage").mock(return_value=error(400, "chat not found"))

    deps = telegram_notify_deps(sessionmaker, telegram_http)
    outcome, retries = await run_like_arq(deps, 7, max_tries=NOTIFY_MAX_TRIES)
    assert outcome == "gave_up"
    assert [r.defer_score for r in retries] == [
        int(timedelta(seconds=s).total_seconds() * 1000) for s in (10, 30, 90, 270)
    ]
    assert route.call_count == NOTIFY_MAX_TRIES  # 4xx: no in-process retry
    assert await notification_rows(sessionmaker) == 0  # released: a later run may still send


async def test_retry_after_from_telegram_sets_the_minimum_deferral(
    sessionmaker: async_sessionmaker[AsyncSession],
    telegram_http: httpx.AsyncClient,
    telegram: respx.MockRouter,
) -> None:
    athlete_id = await create_athlete(sessionmaker)
    async with sessionmaker.begin() as session:
        await ActivityRepository(session).upsert_many(athlete_id, [strava_activity(7)])
    telegram.post(f"{BOT_URL}/sendMessage").mock(
        side_effect=[error(429, "slow", retry_after=120)] * 2 + [ok({})]
    )
    outcome, retries = await run_like_arq(
        telegram_notify_deps(sessionmaker, telegram_http), 7, max_tries=NOTIFY_MAX_TRIES
    )
    assert outcome == "sent"
    assert [r.defer_score for r in retries] == [120_000]


async def test_unknown_delivery_keeps_the_claim(
    sessionmaker: async_sessionmaker[AsyncSession],
    telegram_http: httpx.AsyncClient,
    telegram: respx.MockRouter,
) -> None:
    athlete_id = await create_athlete(sessionmaker)
    async with sessionmaker.begin() as session:
        await ActivityRepository(session).upsert_many(athlete_id, [strava_activity(7)])
    route = telegram.post(f"{BOT_URL}/sendMessage").mock(side_effect=httpx.ReadTimeout("slow"))
    deps = telegram_notify_deps(sessionmaker, telegram_http)
    assert await send_new_activity(deps, 7) == "unknown"
    assert await send_new_activity(deps, 7) == "duplicate"
    assert route.call_count == 1  # never risk a second message
    assert await notification_rows(sessionmaker) == 1


async def test_deleted_activity_and_disabled_notifier_send_nothing(
    sessionmaker: async_sessionmaker[AsyncSession],
    telegram_http: httpx.AsyncClient,
    send: respx.Route,
) -> None:
    athlete_id = await create_athlete(sessionmaker)
    async with sessionmaker.begin() as session:
        repo = ActivityRepository(session)
        await repo.upsert_many(athlete_id, [strava_activity(7), strava_activity(8)])
        await repo.soft_delete(8)
    deps = telegram_notify_deps(sessionmaker, telegram_http)
    assert await send_new_activity(deps, 8) == "skipped"
    assert await send_new_activity(deps, 999) == "skipped"
    # Another user's activity: they linked no chat, so nothing goes anywhere.
    other = await create_athlete(sessionmaker, 2002)
    async with sessionmaker.begin() as session:
        await ActivityRepository(session).upsert_many(other, [strava_activity(9)])
    assert await send_new_activity(deps, 9) == "disabled"
    assert await send_new_activity(replace(deps, notifier=NullNotifier()), 7) == "sent"
    assert send.call_count == 0


# ---------------------------------------------------------------- one session once (P9.15)

T = datetime(2026, 11, 2, 10, 0, tzinfo=UTC)  # a gym session's start
MATCH = timedelta(minutes=20)  # `HEVY_STRAVA_MATCH_MINUTES`' default, which the deps carry
ALICE_CHAT, BOB_CHAT = 5101, 5202


@dataclass(frozen=True, slots=True)
class Lifter:
    """A user connected to Hevy and to Strava, with a linked chat."""

    account: Account
    athlete_id: int


async def _lifter(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, n: int, chat: int
) -> Lifter:
    user = await create_user(sessionmaker, f"lifter{n}@example.com")
    cipher = TokenCipher.from_settings(settings)
    await connect_hevy(
        sessionmaker, cipher, user.id, hevy_user_id=f"hevy-user-{n}", key=f"fake-hevy-key-{n}"
    )
    await link_chat(sessionmaker, chat, user.id)
    return Lifter(user, await create_athlete(sessionmaker, 8300 + n, user_id=user.id))


@pytest.fixture
async def alice(
    sessionmaker: async_sessionmaker[AsyncSession], integration_settings: Settings
) -> Lifter:
    return await _lifter(sessionmaker, integration_settings, 1, ALICE_CHAT)


@pytest.fixture
async def bob(
    sessionmaker: async_sessionmaker[AsyncSession], integration_settings: Settings
) -> Lifter:
    return await _lifter(sessionmaker, integration_settings, 2, BOB_CHAT)


async def _strava(
    sessionmaker: async_sessionmaker[AsyncSession],
    lifter: Lifter,
    strava_id: int,
    start: datetime,
    sport: str = "WeightTraining",
) -> int:
    """An activity upserted as the webhook's processing upserts it (no match job run)."""
    activity = strava_activity(strava_id, sport_type=sport, start_date=start.isoformat())
    async with sessionmaker.begin() as session:
        await ActivityRepository(session).upsert_many(lifter.athlete_id, [activity])
    return strava_id


async def _hevy(
    sessionmaker: async_sessionmaker[AsyncSession], lifter: Lifter, hevy_id: str, start: datetime
) -> int:
    """A Hevy workout of one hour, applied as the webhook applies it; its `workouts.id`."""
    end = start + timedelta(hours=1)
    workout = HevyWorkout.model_validate(
        hevy_workout_json(
            hevy_id,
            start=start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            end=end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            updated_at=(end + timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
    )
    applied = await apply_updated(sessionmaker, lifter.account.id, workout, T, match_window=MATCH)
    assert applied.inserted is not None
    return applied.inserted.workout_id


async def _link(sessionmaker: async_sessionmaker[AsyncSession], workout_id: int) -> int | None:
    async with sessionmaker() as session:
        found: int | None = await session.scalar(
            select(Workout.strava_activity_id).where(Workout.id == workout_id)
        )
    return found


async def _claims(sessionmaker: async_sessionmaker[AsyncSession]) -> list[tuple[int, str, int]]:
    async with sessionmaker() as session:
        rows = await session.execute(
            select(Notification.user_id, Notification.kind, Notification.object_id).order_by(
                Notification.id
            )
        )
    return [(user_id, kind, object_id) for user_id, kind, object_id in rows.tuples()]


def _linked_counted() -> float:
    labels = {"channel": "telegram", "outcome": "linked"}
    return REGISTRY.get_sample_value("notifications_total", labels) or 0.0


def _skipped(entries: list[dict[str, object]]) -> list[dict[str, object]]:
    return [e for e in entries if e["event"] == "notification_skipped"]


async def test_an_activity_a_hevy_workout_links_to_is_not_announced(
    sessionmaker: async_sessionmaker[AsyncSession],
    telegram_http: httpx.AsyncClient,
    send: respx.Route,
    alice: Lifter,
    bob: Lifter,
) -> None:
    """Hevy first: alice's workout at 10:00, then her `WeightTraining` at 10:05, which the match
    job links. Her activity is skipped as `linked`: nothing claimed, nothing sent, one
    `notification_skipped` line. Bob's `WeightTraining` at 10:05 is linked from an app workout,
    as the demo seed links them: only a Hevy workout has its own message, so his is sent."""
    hers = await _hevy(sessionmaker, alice, "0d3c2b1a-0000-4000-8000-00000000c0a1", T)
    alice_activity = await _strava(sessionmaker, alice, 970_001, T + timedelta(minutes=5))
    assert await match_activities(sessionmaker, alice.account.id, [alice_activity], MATCH) == 1
    assert await _link(sessionmaker, hers) == alice_activity
    bob_activity = await _strava(sessionmaker, bob, 970_002, T + timedelta(minutes=5))
    async with sessionmaker.begin() as session:
        session.add(
            Workout(
                user_id=bob.account.id,
                client_id=uuid.uuid4(),
                started_at=T,
                ended_at=T + timedelta(hours=1),
                strava_activity_id=bob_activity,
            )
        )
    deps = telegram_notify_deps(sessionmaker, telegram_http)
    linked_before = _linked_counted()

    with structlog.testing.capture_logs() as entries:
        outcomes = [
            await send_new_activity(deps, alice_activity),
            await send_new_activity(deps, bob_activity),
        ]

    assert outcomes == ["linked", "sent"]
    assert [m["chat_id"] for m in sent_messages(send)] == [BOB_CHAT]
    assert await _claims(sessionmaker) == [(bob.account.id, "new_activity", bob_activity)]
    assert _skipped(entries) == [
        {
            "event": "notification_skipped",
            "log_level": "info",
            "activity_id": alice_activity,
            "reason": "hevy_workout",
        }
    ]
    assert _linked_counted() - linked_before == 1


async def test_an_activity_a_hevy_workout_would_link_to_is_not_announced(
    sessionmaker: async_sessionmaker[AsyncSession],
    telegram_http: httpx.AsyncClient,
    send: respx.Route,
    alice: Lifter,
    bob: Lifter,
) -> None:
    """The race of Q13: the webhook's processing queues the message and the match job at once,
    and the message job runs first. Alice's workout at 10:00 has no link yet, and her
    `WeightTraining` at 10:05 is skipped all the same. Bob's workout at 10:00 and his
    `WeightTraining` at 10:25, outside the window: not his workout's, so it is sent."""
    hers = await _hevy(sessionmaker, alice, "0d3c2b1a-0000-4000-8000-00000000c0b1", T)
    alice_activity = await _strava(sessionmaker, alice, 970_011, T + timedelta(minutes=5))
    his = await _hevy(sessionmaker, bob, "0d3c2b1a-0000-4000-8000-00000000c0b2", T)
    bob_activity = await _strava(sessionmaker, bob, 970_012, T + timedelta(minutes=25))
    assert (await _link(sessionmaker, hers), await _link(sessionmaker, his)) == (None, None)
    deps = telegram_notify_deps(sessionmaker, telegram_http)

    assert await send_new_activity(deps, alice_activity) == "linked"
    assert await send_new_activity(deps, bob_activity) == "sent"
    assert [m["chat_id"] for m in sent_messages(send)] == [BOB_CHAT]
    assert await _claims(sessionmaker) == [(bob.account.id, "new_activity", bob_activity)]


async def test_strava_first_both_messages_are_sent(
    sessionmaker: async_sessionmaker[AsyncSession],
    telegram_http: httpx.AsyncClient,
    send: respx.Route,
    alice: Lifter,
    bob: Lifter,
) -> None:
    """Alice's `WeightTraining` at 10:05 arrives before any Hevy workout of hers: it is
    announced. Bob's Hevy workout at 10:00 is not hers and changes nothing. Her Hevy workout at
    10:00 then arrives, links the activity, and its summary is sent too: two messages, two
    claims."""
    await _hevy(sessionmaker, bob, "0d3c2b1a-0000-4000-8000-00000000c0c2", T)
    alice_activity = await _strava(sessionmaker, alice, 970_021, T + timedelta(minutes=5))
    deps = telegram_notify_deps(sessionmaker, telegram_http)

    assert await send_new_activity(deps, alice_activity) == "sent"
    hers = await _hevy(sessionmaker, alice, "0d3c2b1a-0000-4000-8000-00000000c0c1", T)
    assert await _link(sessionmaker, hers) == alice_activity
    assert await send_hevy_summary(deps, hers) == "sent"

    assert [m["chat_id"] for m in sent_messages(send)] == [ALICE_CHAT, ALICE_CHAT]
    assert await _claims(sessionmaker) == [
        (alice.account.id, "new_activity", alice_activity),
        (alice.account.id, "hevy_workout", hers),
    ]


async def test_the_skip_takes_the_window_from_the_setting(
    sessionmaker: async_sessionmaker[AsyncSession],
    telegram_http: httpx.AsyncClient,
    send: respx.Route,
    alice: Lifter,
    bob: Lifter,
) -> None:
    """With `HEVY_STRAVA_MATCH_MINUTES` at 30, alice's `WeightTraining` 25 minutes after her
    workout is its twin and is skipped; bob's, 35 minutes after his, is announced."""
    await _hevy(sessionmaker, alice, "0d3c2b1a-0000-4000-8000-00000000c0d1", T)
    alice_activity = await _strava(sessionmaker, alice, 970_031, T + timedelta(minutes=25))
    await _hevy(sessionmaker, bob, "0d3c2b1a-0000-4000-8000-00000000c0d2", T)
    bob_activity = await _strava(sessionmaker, bob, 970_032, T + timedelta(minutes=35))
    deps = telegram_notify_deps(sessionmaker, telegram_http)
    deps = replace(
        deps, settings=deps.settings.model_copy(update={"hevy_strava_match_minutes": 30})
    )

    assert await send_new_activity(deps, alice_activity) == "linked"
    assert await send_new_activity(deps, bob_activity) == "sent"
    assert [m["chat_id"] for m in sent_messages(send)] == [BOB_CHAT]
