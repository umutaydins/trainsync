"""Failure mode: Hevy's webhook never arrives (P9.15 spec acceptance row 3; ADR 0040, "Webhook"
and "Sync by events"). The incremental sync imports the workout and queues its summary, which is
sent once; a workout logged three hours after it ended is imported without one
(`HEVY_SUMMARY_MAX_AGE_MINUTES`); the next sync, which reads both again within its overlap, and a
late delivery of the workout, as Hevy's retry would be, queue none.

The API runs in process with Hevy on; fake_hevy's `/_control/webhook` delivers into it as Hevy
does, and fake_hevy and the jobs share one fake clock. The jobs are called as the worker calls
them, each taken from Redis before it runs, so a job the code queues a second time shows up."""

from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
import structlog
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_hevy.app import create_app as create_fake_hevy
from fake_hevy.config import FakeHevyConfig
from fake_hevy.state import FakeHevyState
from fake_strava.clock import FakeClock
from tests.fault.helpers import (
    GET_WORKOUT,
    RecordingNotifier,
    deliver_hevy_webhook,
    hevy_calls,
    hevy_webhook_deps,
    save_hevy_workout,
    take_jobs,
)
from tests.support.accounts import create_user, signed_in
from tests.support.hevy import fake_backed_client
from tests.support.hevy_connections import KEY_1, connect_hevy
from tests.support.hevy_links import job_ctx
from tests.support.hevy_webhooks import new_secret, webhook_events
from tests.support.hevy_workouts import rows_of
from tests.support.linked import link_chat
from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import ArqJobQueue
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.coach.packs import messages_for
from trainsync.modules.hevy.tasks import hevy_backfill, hevy_sync, hevy_sync_templates
from trainsync.modules.notifications.hevy_summary import notify_hevy_workout
from trainsync.modules.notifications.tasks import NOTIFY_CTX_KEY, NotifyDeps
from trainsync.modules.sync.webhooks import process_event
from trainsync.modules.training.workout_detail import progression_rules

ALICE_CHAT = 6161


@pytest.fixture
async def api_app(hevy_settings: Settings) -> AsyncIterator[FastAPI]:
    """The API in process with Hevy on: `/webhooks/hevy` and the secret routes answer only
    then."""
    app = create_app(hevy_settings)
    async with LifespanManager(app):
        yield app


@pytest.fixture
def fake_hevy_app(
    fake_hevy_config: FakeHevyConfig, fake_clock: FakeClock, api_app: FastAPI
) -> FastAPI:
    """fake_hevy, whose `/_control/webhook` delivers straight into the API in process."""
    return create_fake_hevy(fake_hevy_config, fake_clock, httpx.ASGITransport(app=api_app))


def _synced(entries: list[dict[str, Any]]) -> tuple[int, int, int]:
    """(events, updated, unchanged) of the run's `hevy_synced` line."""
    (line,) = [e for e in entries if e["event"] == "hevy_synced"]
    return line["events"], line["updated"], line["unchanged"]


async def test_the_sync_imports_a_workout_whose_webhook_never_came_and_sends_its_summary_once(
    api_app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_settings: Settings,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    fake_clock: FakeClock,
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    queue: ArqJobQueue = api_app.state.job_queue
    hevy = fake_backed_client(fake_hevy_client, hevy_settings, clock=fake_clock.now)
    account = fake_hevy.account_number(1)
    await connect_hevy(sessionmaker, cipher, alice.id, hevy_user_id=account.id, key=KEY_1)

    def ctx(job: str) -> dict[str, Any]:
        return job_ctx(sessionmaker, cipher, hevy, job, queue=queue, clock=fake_clock.now)

    # Her links and her first import, finished; her secret, set up at Hevy.
    assert await hevy_sync_templates(ctx(f"hevy-templates:{alice.id}"), alice.id) == "synced"
    assert await hevy_backfill(ctx(f"hevy-backfill:{alice.id}"), alice.id) == "finished"
    assert await take_jobs(queue.pool) == []
    async with signed_in(api_app, alice) as api:
        authorization = await new_secret(api)
    await link_chat(sessionmaker, ALICE_CHAT, alice.id)
    imported = await rows_of(sessionmaker, alice.id)

    # She saves a workout that ended ten minutes ago, and logs one that ended three hours ago;
    # Hevy's webhook for either never comes.
    fake_clock.advance(timedelta(minutes=10))
    now = fake_clock.now()
    recent = await save_hevy_workout(fake_hevy_client, now, timedelta(minutes=10))
    late = await save_hevy_workout(fake_hevy_client, now, timedelta(hours=3))

    # Her incremental sync imports both and queues the summary of the recent one only.
    fake_clock.advance(timedelta(minutes=1))
    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync(ctx(f"hevy-sync:{alice.id}"), alice.id) == "synced"
    events, updated, _ = _synced(entries)
    assert updated == 2 <= events
    synced = await rows_of(sessionmaker, alice.id)
    ids = {w["hevy_workout_id"]: w["workout_id"] for w in synced["hevy_workouts"]}
    assert {recent, late} <= set(ids)
    assert len(ids) == len(imported["hevy_workouts"]) + 2
    summary = ids[recent]
    assert await take_jobs(queue.pool) == [
        ("notify_hevy_workout", (summary,), f"notify-hevy:{summary}")
    ]

    # The summary, sent once.
    notifier = RecordingNotifier()
    notify = NotifyDeps(
        sessionmaker,
        notifier,
        hevy_settings,
        fake_clock.now,
        messages_for(hevy_settings),
        progression_rules(hevy_settings),
    )
    job: dict[str, Any] = {NOTIFY_CTX_KEY: notify, "job_try": 1, "job_id": f"notify-hevy:{summary}"}
    assert await notify_hevy_workout(job, summary) == "sent"
    assert [(chat, text.splitlines()[0]) for chat, text in notifier.sent] == [
        (str(ALICE_CHAT), "Workout from Hevy")
    ]

    # Fifteen minutes later her next sync reads both again within its overlap: nothing queued.
    fake_clock.advance(timedelta(minutes=15))
    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync(ctx(f"hevy-sync:{alice.id}"), alice.id) == "synced"
    events, updated, unchanged = _synced(entries)
    assert (updated, unchanged) == (0, events)
    assert events >= 2
    assert await take_jobs(queue.pool) == []

    # Hevy delivers the recent workout late, as its retry would: unchanged, nothing queued.
    assert await deliver_hevy_webhook(fake_hevy_client, authorization, recent) == 200
    (event,) = await webhook_events(sessionmaker)
    assert await take_jobs(queue.pool) == [
        ("process_webhook_event", (event.id,), f"webhook:{event.id}")
    ]
    deps = hevy_webhook_deps(sessionmaker, ctx("unused"), fake_clock.now)
    assert (await process_event(deps, event.id)).status == "unchanged"
    assert hevy_calls(fake_hevy, GET_WORKOUT) == 1
    assert await take_jobs(queue.pool) == []
    assert await rows_of(sessionmaker, alice.id) == synced
    assert len(notifier.sent) == 1
