"""Failure mode: Hevy delivers one webhook three times at once (P9.15 spec acceptance row 2; ADR
0040, "Webhook"; ADR 0008; ADR 0012). One event is stored, one job queued, one fetch made and one
summary sent; the incremental sync that reads the workout afterwards queues no second summary.

The API runs in process with Hevy on; fake_hevy's `/_control/webhook` delivers into it as Hevy
does, and fake_hevy and the jobs share one fake clock. The jobs are called as the worker calls
them, each taken from Redis before it runs, so a job the code queues a second time shows up."""

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
import structlog
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import select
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
    metric,
    save_hevy_workout,
    take_jobs,
)
from tests.support.accounts import create_user, signed_in
from tests.support.hevy import fake_backed_client
from tests.support.hevy_connections import KEY_1, KEY_2, connect_hevy
from tests.support.hevy_links import job_ctx
from tests.support.hevy_webhooks import dedup_key, intake_count, new_secret, webhook_events
from tests.support.hevy_workouts import rows_of
from tests.support.linked import link_chat
from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import ArqJobQueue
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.coach.packs import messages_for
from trainsync.modules.hevy.tasks import hevy_backfill, hevy_sync, hevy_sync_templates
from trainsync.modules.notifications.hevy_summary import notify_hevy_workout
from trainsync.modules.notifications.models import Notification
from trainsync.modules.notifications.tasks import NOTIFY_CTX_KEY, NotifyDeps
from trainsync.modules.sync.webhooks import process_event
from trainsync.modules.training.workout_detail import progression_rules

ALICE_CHAT = 5151
EMPTY: dict[str, list[dict[str, object]]] = {
    "workouts": [],
    "workout_sets": [],
    "hevy_workouts": [],
}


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


async def _claims(sessionmaker: async_sessionmaker[AsyncSession]) -> list[tuple[str, int]]:
    async with sessionmaker() as session:
        rows = await session.execute(
            select(Notification.kind, Notification.object_id).order_by(Notification.id)
        )
    return [(kind, object_id) for kind, object_id in rows.tuples()]


async def test_one_delivery_three_times_is_one_event_one_fetch_one_summary(
    api_app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_settings: Settings,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    fake_clock: FakeClock,
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    queue: ArqJobQueue = api_app.state.job_queue
    hevy = fake_backed_client(fake_hevy_client, hevy_settings, clock=fake_clock.now)
    for user, number, key in ((alice, 1, KEY_1), (bob, 2, KEY_2)):
        account = fake_hevy.account_number(number)
        await connect_hevy(sessionmaker, cipher, user.id, hevy_user_id=account.id, key=key)

    def ctx(job: str) -> dict[str, Any]:
        return job_ctx(sessionmaker, cipher, hevy, job, queue=queue, clock=fake_clock.now)

    # Alice's links and her first import, finished; a secret for each, set up at Hevy.
    assert await hevy_sync_templates(ctx(f"hevy-templates:{alice.id}"), alice.id) == "synced"
    assert await hevy_backfill(ctx(f"hevy-backfill:{alice.id}"), alice.id) == "finished"
    assert await take_jobs(queue.pool) == []
    secrets = {}
    for user in (alice, bob):
        async with signed_in(api_app, user) as api:
            secrets[user.id] = await new_secret(api)
    await link_chat(sessionmaker, ALICE_CHAT, alice.id)
    imported = await rows_of(sessionmaker, alice.id)

    # She saves a workout that ended five minutes ago; Hevy delivers it three times at once.
    fake_clock.advance(timedelta(minutes=10))
    workout_id = await save_hevy_workout(fake_hevy_client, fake_clock.now(), timedelta(minutes=5))
    queued, duplicate = intake_count("queued"), intake_count("duplicate")
    statuses = await asyncio.gather(
        *(deliver_hevy_webhook(fake_hevy_client, secrets[alice.id], workout_id) for _ in "abc")
    )

    assert statuses == [200, 200, 200]
    assert (intake_count("queued") - queued, intake_count("duplicate") - duplicate) == (1, 2)
    (event,) = await webhook_events(sessionmaker)
    assert (event.source, event.dedup_key, event.payload) == (
        "hevy",
        dedup_key(alice.id, workout_id),
        {"user_id": alice.id, "workout_id": workout_id},
    )
    assert await take_jobs(queue.pool) == [
        ("process_webhook_event", (event.id,), f"webhook:{event.id}")
    ]

    # The worker processes it: one fetch; the event again is nothing.
    deps = hevy_webhook_deps(sessionmaker, ctx("unused"), fake_clock.now)
    assert (await process_event(deps, event.id)).status == "applied"
    assert (await process_event(deps, event.id)).status == "skipped"
    assert hevy_calls(fake_hevy, GET_WORKOUT) == 1
    after = await rows_of(sessionmaker, alice.id)
    (new,) = [w for w in after["hevy_workouts"] if w["hevy_workout_id"] == workout_id]
    assert len(after["hevy_workouts"]) == len(imported["hevy_workouts"]) + 1
    summary = new["workout_id"]
    assert await take_jobs(queue.pool) == [
        ("notify_hevy_workout", (summary,), f"notify-hevy:{summary}")
    ]

    # The summary, sent once; the job run again is a duplicate.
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
    duplicates = metric("notifications_total", channel="recording", outcome="hevy_duplicate")
    assert await notify_hevy_workout(job, summary) == "sent"
    assert await notify_hevy_workout(job, summary) == "duplicate"
    assert metric("notifications_total", channel="recording", outcome="hevy_duplicate") == (
        duplicates + 1
    )
    assert [(chat, text.splitlines()[0]) for chat, text in notifier.sent] == [
        (str(ALICE_CHAT), "Workout from Hevy")
    ]
    assert await _claims(sessionmaker) == [("hevy_workout", summary)]

    # Her next incremental sync reads the workout's event again: unchanged, no second summary.
    fake_clock.advance(timedelta(minutes=15))
    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync(ctx(f"hevy-sync:{alice.id}"), alice.id) == "synced"
    (line,) = [e for e in entries if e["event"] == "hevy_synced"]
    assert line["events"] >= 1
    assert (line["updated"], line["deleted"], line["unchanged"]) == (0, 0, line["events"])
    assert await take_jobs(queue.pool) == []
    assert await rows_of(sessionmaker, alice.id) == after

    # Bob delivers the same workout id with his own secret: his account has no such workout, so
    # Hevy answers him 404 and nothing of his is written (R4).
    assert await deliver_hevy_webhook(fake_hevy_client, secrets[bob.id], workout_id) == 200
    (bobs,) = [e for e in await webhook_events(sessionmaker) if e.id != event.id]
    assert bobs.payload == {"user_id": bob.id, "workout_id": workout_id}
    assert await take_jobs(queue.pool) == [
        ("process_webhook_event", (bobs.id,), f"webhook:{bobs.id}")
    ]
    assert (await process_event(deps, bobs.id)).status == "not_found"
    assert (hevy_calls(fake_hevy, GET_WORKOUT, "200"), hevy_calls(fake_hevy, GET_WORKOUT)) == (1, 2)
    assert await rows_of(sessionmaker, bob.id) == EMPTY
    assert await rows_of(sessionmaker, alice.id) == after
    assert await take_jobs(queue.pool) == []
    assert len(notifier.sent) == 1
