"""Small helpers shared by the fault-injection modules."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

import httpx
from arq import Retry
from arq.connections import ArqRedis
from arq.constants import default_queue_name, job_key_prefix
from prometheus_client import REGISTRY
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_hevy.state import FakeHevyState
from fake_strava.state import FakeStravaState
from trainsync.modules.activities.models import Activity
from trainsync.modules.hevy.tasks import HEVY_CTX_KEY
from trainsync.modules.hevy.webhook import handle_webhook_event
from trainsync.modules.sync.models import WebhookEvent, WebhookSource
from trainsync.modules.sync.webhooks import WebhookDeps, process_event

LIST = "GET /api/v3/athlete/activities"
GET_ACTIVITY = "GET /api/v3/activities/{activity_id}"
TOKEN = "POST /oauth/token"
# fake_hevy's events feed, which the Hevy import and sync read (P9.14).
EVENTS = "GET /v1/workouts/events"
# fake_hevy's one workout, which the processing of a Hevy webhook event fetches (P9.15).
GET_WORKOUT = "GET /v1/workouts/{workout_id}"
# A workout added through fake_hevy's `/_control/workouts`: nine exercises of 15 minutes each.
SHOWCASE = timedelta(minutes=135)

# (function, args, job id) of a queued arq job.
Job = tuple[str, tuple[object, ...], str]


@dataclass
class ManualClock:
    now: datetime = datetime(2026, 10, 17, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


def fake_calls(fake: FakeStravaState, endpoint: str, status: str | None = None) -> int:
    by_status = fake.stats_json()["requests"].get(endpoint, {})
    if status is not None:
        return int(by_status.get(status, 0))
    return int(sum(by_status.values()))


async def job_outcome(job: Awaitable[str]) -> str | Retry:
    """What a job answers, or the `Retry` it raised: arq puts the job back for `defer_score` ms."""
    try:
        return await job
    except Retry as retry:
        return retry


def hevy_calls(fake: FakeHevyState, endpoint: str, status: str | None = None) -> int:
    """The requests fake_hevy answered on `endpoint`, with `status` if given."""
    by_status = fake.stats_json()["requests"].get(endpoint, {})
    if status is not None:
        return int(by_status.get(status, 0))
    return int(sum(by_status.values()))


def metric(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


async def visible_activities(sessionmaker: async_sessionmaker[AsyncSession]) -> dict[int, str]:
    """Strava id → name of every activity a reader would see."""
    async with sessionmaker() as session:
        rows = await session.execute(
            select(Activity.strava_activity_id, Activity.name).where(Activity.deleted_at.is_(None))
        )
        return {sid: name for sid, name in rows.all()}


async def count_activities(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    async with sessionmaker() as session:
        return await session.scalar(select(func.count()).select_from(Activity)) or 0


async def drain_webhooks(
    deps: WebhookDeps, sessionmaker: async_sessionmaker[AsyncSession]
) -> list[str]:
    """Play the worker: process pending events in arrival order."""
    async with sessionmaker() as session:
        ids = (
            await session.scalars(
                select(WebhookEvent.id)
                .where(WebhookEvent.status == "pending")
                .order_by(WebhookEvent.id)
            )
        ).all()
    return [(await process_event(deps, event_id)).status for event_id in ids]


async def take_jobs(pool: ArqRedis) -> list[Job]:
    """Every job in the queue, deferred ones included, each taken off it as a worker takes it up:
    a job the code queues again under the same id shows up in the next call."""
    jobs = await pool.queued_jobs()
    for job in jobs:
        await pool.zrem(default_queue_name, job.job_id or "")
        await pool.delete(f"{job_key_prefix}{job.job_id}")
    return sorted((job.function, tuple(job.args), job.job_id or "") for job in jobs)


@dataclass
class RecordingNotifier:
    """A channel that keeps every message it is given, as (chat, text)."""

    channel: str = "recording"
    sent: list[tuple[str, str]] = field(default_factory=list)

    async def send(self, chat_ref: str, text: str) -> None:
        self.sent.append((chat_ref, text))


class _NoStrava:
    """A Hevy event never asks Strava."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"a Hevy event called Strava ({name})")


def hevy_webhook_deps(
    sessionmaker: async_sessionmaker[AsyncSession],
    hevy_ctx: dict[str, Any],
    clock: Callable[[], datetime],
) -> WebhookDeps:
    """`process_event`'s deps as the worker's `startup` wires them for a Hevy event: the Hevy
    handler on the `HevyDeps` of the Hevy jobs' ctx (`job_ctx`)."""
    handler = partial(handle_webhook_event, hevy_ctx[HEVY_CTX_KEY])
    return WebhookDeps(sessionmaker, _NoStrava(), clock, handlers={WebhookSource.HEVY: handler})


async def save_hevy_workout(
    fake_hevy_client: httpx.AsyncClient, now: datetime, ended_ago: timedelta
) -> str:
    """A workout the user of fake_hevy's first account saves in the Hevy app at `now`, which
    ended `ended_ago` before: its Hevy id."""
    start = now - ended_ago - SHOWCASE
    answer = await fake_hevy_client.post(
        "/_control/workouts", json={"action": "add", "start_time": start.isoformat()}
    )
    assert answer.status_code == 200, answer.text
    workout = answer.json()["workout"]
    assert datetime.fromisoformat(workout["end_time"]) == now - ended_ago
    workout_id: str = workout["id"]
    return workout_id


async def deliver_hevy_webhook(
    fake_hevy_client: httpx.AsyncClient, authorization: str, workout_id: str
) -> int | None:
    """One delivery as Hevy makes it (fake_hevy's `/_control/webhook`), into the API in process
    that the test's fake_hevy delivers to: the status the API answered."""
    answer = await fake_hevy_client.post(
        "/_control/webhook",
        json={
            "target_url": "http://api/webhooks/hevy",
            "workout_id": workout_id,
            "authorization": authorization,
        },
    )
    assert answer.status_code == 200, answer.text
    status: int | None = answer.json()["status"]
    return status
