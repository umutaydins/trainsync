"""P9.15 spec item 4, ADR 0040 "Webhook", ADR 0008: a stored Hevy event goes through the shared
`process_webhook_event`, which hands it to the Hevy handler the worker injects. The handler stores
when Hevy last reached trainsync (`last_webhook_at`, the event's `received_at`, never moving
back), fetches the workout with the event's user's key at high priority and applies it as the
sync does, under `lock_live` first. Hevy's 404 writes nothing; Hevy off, a paused or a
disconnecting connection is `ignored`; a rate limit or the open breaker puts the event back to
`pending`; a fetch that keeps failing ends as a dead letter after the same attempts as a Strava
event, retried by the cron of ADR 0008 and never by arq. No line holds a title, a note or the
secret."""

import hashlib
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

import httpx
import pytest
import structlog
from arq import Retry
from arq.connections import ArqRedis
from arq.worker import Worker
from fastapi import FastAPI
from prometheus_client import REGISTRY
from pydantic import SecretStr
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from fake_hevy.seed import FakeExercise, FakeSet, FakeWorkout, template
from fake_hevy.state import FakeHevyState
from tests.support.accounts import Account, signed_in
from tests.support.fake_server import run_fake_hevy
from tests.support.hevy import NOW, ManualClock, fake_backed_client
from tests.support.hevy_connections import KEY_1, KEY_2, connect_hevy, connection_of
from tests.support.hevy_links import builtin_id, job_ctx, link_template
from tests.support.hevy_webhooks import dedup_key, deliver, new_secret, token_of, webhook_events
from tests.support.hevy_workouts import rows_of
from tests.support.linked import link_chat
from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import create_arq_redis, redis_settings
from trainsync.core.metrics import HEVY_WEBHOOK_ASPECT
from trainsync.core.settings import Settings
from trainsync.entrypoints.worker.settings import WorkerSettings
from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.errors import HevyCircuitOpen, HevyRateLimited
from trainsync.integrations.hevy.models import Workout
from trainsync.integrations.resilience.retry import RetryPolicy
from trainsync.modules.hevy.access import HevyAccess
from trainsync.modules.hevy.apply import apply_updated
from trainsync.modules.hevy.models import HevyStatus, LinkOrigin
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.hevy.tasks import HEVY_CTX_KEY
from trainsync.modules.hevy.webhook import handle_webhook_event
from trainsync.modules.notifications.models import Notification
from trainsync.modules.sync.context import CTX_KEY
from trainsync.modules.sync.models import WebhookEvent, WebhookSource
from trainsync.modules.sync.webhook_repository import (
    MAX_ATTEMPTS,
    WebhookEventRepository,
    next_retry_at,
)
from trainsync.modules.sync.webhook_retry import retry_job_id, retry_webhooks_once
from trainsync.modules.sync.webhooks import WebhookDeps, process_event, process_webhook_event

BENCH = template("79D0BB3A")  # in the committed map: the built-in bench press
SQUAT = template("D04AC939")  # a built-in these tests leave without a link
W1, W2, W3 = (f"0d3c2b1a-0000-4000-8000-0000000000d{n}" for n in (1, 2, 3))
GET_WORKOUT = "GET /v1/workouts/{workout_id}"
# When the intake stored the event: two minutes before the jobs' clock (NOW, 12:07).
RECEIVED = datetime(2026, 10, 17, 12, 5, tzinfo=UTC)
# The events paths queue the template sync this late (A15): one per user per 15 minutes at most.
TEMPLATE_DEFER = timedelta(minutes=15)
EMPTY = {"workouts": [], "workout_sets": [], "hevy_workouts": []}


def _fake_workout(
    workout_id: str,
    exercises: list[FakeExercise],
    title: str = "Push",
    description: str | None = None,
) -> FakeWorkout:
    """From 17:00 to 18:00 on 16 October 2026, saved a minute later."""
    start = datetime(2026, 10, 16, 17, 0, tzinfo=UTC)
    saved = start + timedelta(hours=1, minutes=1)
    return FakeWorkout(
        id=workout_id,
        title=title,
        start_time=start,
        end_time=start + timedelta(hours=1),
        created_at=saved,
        updated_at=saved,
        exercises=exercises,
        description=description,
    )


def _bench(weight: float = 60) -> list[FakeExercise]:
    return [
        FakeExercise(0, BENCH, [FakeSet(0, "normal", weight, 8), FakeSet(1, "normal", weight, 6)])
    ]


async def _connected(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    user: Account,
    number: int,
    *,
    status: HevyStatus = HevyStatus.ACTIVE,
    key: str | None = None,
) -> None:
    """Connected to fake_hevy's `number`-th account (its seeded key unless `key`), the bench
    linked to the built-in."""
    await connect_hevy(
        sessionmaker,
        cipher,
        user.id,
        hevy_user_id=fake_hevy.account_number(number).id,
        key=key or (KEY_1 if number == 1 else KEY_2),
        status=status,
    )
    bench = await builtin_id(sessionmaker, "bench-press")
    await link_template(
        sessionmaker, user.id, BENCH.id, origin=LinkOrigin.BUILTIN, exercise_id=bench
    )


@dataclass
class _Queue:
    """Records the template syncs queued, with their delay, and the summaries queued; any other
    job fails the test."""

    templates: list[tuple[int, timedelta | None]] = field(default_factory=list)
    summaries: list[int] = field(default_factory=list)

    async def enqueue_hevy_sync_templates(
        self, user_id: int, *, defer: timedelta | None = None
    ) -> bool:
        self.templates.append((user_id, defer))
        return True

    async def enqueue_hevy_summary(self, workout_id: int) -> bool:
        self.summaries.append(workout_id)
        return True


class _NoStrava:
    async def get_activity(self, athlete_id: int, activity_id: int, **_: Any) -> Any:
        raise AssertionError("a Hevy event never asks Strava")


def _deps(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    *,
    queue: _Queue | None = None,
    clock: Callable[[], datetime] = lambda: NOW,
    enabled: bool = True,
    access: HevyAccess | None = None,
) -> WebhookDeps:
    """`process_event`'s deps as the worker's `startup` builds them, the Hevy handler included."""
    ctx = job_ctx(
        sessionmaker,
        cipher,
        hevy_client,
        "unused",
        queue=queue or _Queue(),  # type: ignore[arg-type]
        clock=clock,
        enabled=enabled,
        access=access,
    )
    handler = partial(handle_webhook_event, ctx[HEVY_CTX_KEY])
    return WebhookDeps(sessionmaker, _NoStrava(), clock, handlers={WebhookSource.HEVY: handler})


@dataclass
class _Worker:
    """The parts of `WorkerContext` that `process_webhook_event` reads."""

    deps: WebhookDeps
    redis: Any = None

    @property
    def sessionmaker(self) -> async_sessionmaker[AsyncSession]:
        return self.deps.sessionmaker

    @property
    def strava(self) -> Any:
        return self.deps.strava

    @property
    def webhook_handlers(self) -> Mapping[str, Any]:
        return self.deps.handlers

    def clock(self) -> datetime:
        return self.deps.clock()


async def _stored(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    workout_id: str,
    received_at: datetime = RECEIVED,
) -> int:
    """A Hevy event as the intake stores it, received at `received_at`."""
    async with sessionmaker.begin() as session:
        event_id = await WebhookEventRepository(session).insert_new(
            dedup_key(user_id, workout_id),
            {"user_id": user_id, "workout_id": workout_id},
            source=WebhookSource.HEVY,
        )
        assert event_id is not None
        await session.execute(
            update(WebhookEvent).where(WebhookEvent.id == event_id).values(received_at=received_at)
        )
    return event_id


async def _event(sessionmaker: async_sessionmaker[AsyncSession], event_id: int) -> WebhookEvent:
    async with sessionmaker() as session:
        found = await session.get(WebhookEvent, event_id)
    assert found is not None
    return found


async def _last_webhook_at(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int
) -> datetime | None:
    connection = await connection_of(sessionmaker, user_id)
    assert connection is not None
    return connection.last_webhook_at


def _fetches(fake_hevy: FakeHevyState, status: str | None = None) -> int:
    """The `GET /v1/workouts/{id}` requests fake_hevy answered, with `status` if given."""
    by_status = fake_hevy.stats_json()["requests"].get(GET_WORKOUT, {})
    if status is not None:
        return int(by_status.get(status, 0))
    return int(sum(by_status.values()))


def _processed(status: str) -> float:
    labels = {"aspect": HEVY_WEBHOOK_ASPECT, "status": status}
    return REGISTRY.get_sample_value("webhook_events_total", labels) or 0.0


def _workout(fake: FakeWorkout) -> Workout:
    return Workout.model_validate(fake.to_json())


# ---------------------------------------------------------------- each user, each outcome


async def test_each_delivery_is_fetched_with_its_user_s_key_and_writes_only_their_rows(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """R4 (two values, ADR 0035): alice and bob deliver one workout id, each with their own
    secret, and their accounts hold two workouts of that id. Each event is fetched with its
    user's key, so each writes their own workout. Then bob delivers an id only alice's account
    holds: Hevy answers bob 404, and nothing of bob's or alice's is written."""
    await _connected(sessionmaker, cipher, fake_hevy, alice, 1)
    await _connected(sessionmaker, cipher, fake_hevy, bob, 2)
    fake_hevy.account_number(1).workouts = {
        W1: _fake_workout(W1, _bench(60), "Alice push"),
        W2: _fake_workout(W2, _bench(70), "Alice only"),
    }
    fake_hevy.account_number(2).workouts = {W1: _fake_workout(W1, _bench(100), "Bob push")}
    secrets = {}
    for user in (alice, bob):
        async with signed_in(app, user) as api:
            secrets[user.id] = await new_secret(api)
    for user, workout_id in ((alice, W1), (bob, W1)):
        response = await deliver(app, secrets[user.id], {"workoutId": workout_id})
        assert response.json() == {"status": "queued"}
    deps = _deps(sessionmaker, cipher, hevy_client)

    outcomes = [
        (await process_event(deps, e.id)).status for e in await webhook_events(sessionmaker)
    ]

    assert outcomes == ["applied", "applied"]
    alice_s = await rows_of(sessionmaker, alice.id)
    bob_s = await rows_of(sessionmaker, bob.id)
    assert [w["notes"] for w in alice_s["workouts"]] == ["Alice push"]
    assert [w["notes"] for w in bob_s["workouts"]] == ["Bob push"]
    assert {str(s["weight_kg"]) for s in alice_s["workout_sets"]} == {"60.00"}
    assert {str(s["weight_kg"]) for s in bob_s["workout_sets"]} == {"100.00"}

    assert (await deliver(app, secrets[bob.id], {"workoutId": W2})).status_code == 200
    (third,) = [e for e in await webhook_events(sessionmaker) if e.status == "pending"]
    assert (await process_event(deps, third.id)).status == "not_found"
    assert await rows_of(sessionmaker, bob.id) == bob_s
    assert await rows_of(sessionmaker, alice.id) == alice_s
    assert (_fetches(fake_hevy, "200"), _fetches(fake_hevy, "404")) == (2, 1)


async def test_hevy_s_404_is_processed_and_writes_nothing(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """Spec item 4: a workout Hevy no longer has is `processed` with nothing written; its
    deleted event comes with the incremental sync, which removes it (P9.14)."""
    await _connected(sessionmaker, cipher, fake_hevy, alice, 1)
    fake_hevy.account_number(1).workouts = {}
    await apply_updated(sessionmaker, alice.id, _workout(_fake_workout(W1, _bench())), NOW)
    before = await rows_of(sessionmaker, alice.id)
    event_id = await _stored(sessionmaker, alice.id, W1)
    not_found = _processed("not_found")

    assert (await process_event(_deps(sessionmaker, cipher, hevy_client), event_id)).status == (
        "not_found"
    )

    assert await rows_of(sessionmaker, alice.id) == before
    assert len(before["workouts"]) == 1
    assert (await _event(sessionmaker, event_id)).status == "processed"
    assert _fetches(fake_hevy, "404") == 1
    assert _processed("not_found") - not_found == 1


async def test_a_workout_the_sync_brought_first_is_unchanged(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """The incremental sync imported the workout before the webhook's event was processed: the
    fetched copy writes nothing."""
    await _connected(sessionmaker, cipher, fake_hevy, alice, 1)
    fake = _fake_workout(W1, _bench())
    fake_hevy.account_number(1).workouts = {W1: fake}
    await apply_updated(sessionmaker, alice.id, _workout(fake), NOW)
    before = await rows_of(sessionmaker, alice.id)
    event_id = await _stored(sessionmaker, alice.id, W1)

    assert (await process_event(_deps(sessionmaker, cipher, hevy_client), event_id)).status == (
        "unchanged"
    )
    assert await rows_of(sessionmaker, alice.id) == before


async def test_a_new_workout_queues_its_summary_and_an_edit_or_a_copy_seen_before_none(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """R5, A37: the apply decides "new". Alice's delivery inserts her workout, which ended a day
    ago, and queues its summary (the webhook path has no age bound); the same workout edited at
    Hevy and handled again, and handled once more unchanged, queue none. Bob's delivery of the
    same id is Hevy's 404 for him: none."""
    await _connected(sessionmaker, cipher, fake_hevy, alice, 1)
    await _connected(sessionmaker, cipher, fake_hevy, bob, 2)
    fake = _fake_workout(W1, _bench())
    fake_hevy.account_number(1).workouts = {W1: fake}
    fake_hevy.account_number(2).workouts = {}
    queue = _Queue()
    hevy = job_ctx(sessionmaker, cipher, hevy_client, "unused", queue=queue)[HEVY_CTX_KEY]

    async def handled(user: Account) -> str:
        payload = {"user_id": user.id, "workout_id": W1}
        return (await handle_webhook_event(hevy, payload, RECEIVED))[0]

    with structlog.testing.capture_logs() as entries:
        assert await handled(alice) == "applied"
    (workout_id,) = [w["id"] for w in (await rows_of(sessionmaker, alice.id))["workouts"]]
    assert queue.summaries == [workout_id]
    assert [e for e in entries if e["event"] == "hevy_summary_queued"] == [
        {
            "event": "hevy_summary_queued",
            "log_level": "info",
            "user_id": alice.id,
            "workout_id": workout_id,
            "path": "webhook",
            "summary_enqueued": True,
        }
    ]

    fake.title, fake.updated_at = "Push+", fake.updated_at + timedelta(minutes=5)
    assert await handled(alice) == "applied"
    assert await handled(alice) == "unchanged"
    assert await handled(bob) == "not_found"
    assert queue.summaries == [workout_id]


class _Failing(HevyAccess):
    """Every call fails with `error`, as the client raises it."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    async def call[T](
        self, user_id: int, request: Callable[[HevyClient, SecretStr], Awaitable[T]]
    ) -> T:
        raise self.error


@pytest.mark.parametrize(
    ("error", "resume_at"),
    [
        (HevyRateLimited(NOW + timedelta(seconds=90)), NOW + timedelta(seconds=90)),
        (HevyCircuitOpen(NOW + timedelta(seconds=30)), NOW + timedelta(seconds=30)),
    ],
    ids=["rate limited", "breaker open"],
)
async def test_a_rate_limit_or_the_open_breaker_defers_without_failing(
    error: Exception,
    resume_at: datetime,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """A9: the event goes back to `pending` and arq tries the job again once the window or the
    breaker opens (`Retry`, as a Strava event's `RateLimited` and `CircuitOpen`); it is not
    `failed`, so no attempt of the dead-letter count is spent on it."""
    await _connected(sessionmaker, cipher, fake_hevy, alice, 1)
    fake_hevy.account_number(1).workouts = {W1: _fake_workout(W1, _bench())}
    event_id = await _stored(sessionmaker, alice.id, W1)
    deps = _deps(sessionmaker, cipher, hevy_client, access=_Failing(error))
    deferred = _processed("deferred")

    with structlog.testing.capture_logs() as entries, pytest.raises(Retry) as retry:
        await process_webhook_event({CTX_KEY: _Worker(deps)}, event_id)

    wait = (resume_at - NOW).total_seconds() * 1000
    assert retry.value.defer_score is not None
    assert wait + 1000 <= retry.value.defer_score <= wait + 2000
    stored = await _event(sessionmaker, event_id)
    assert (stored.status, stored.attempts) == ("pending", 1)
    assert _processed("deferred") - deferred == 1
    (line,) = [e for e in entries if e["event"] == "webhook_deferred"]
    assert (line["log_level"], line["source"], line["resume_at"]) == ("info", "hevy", resume_at)
    # Claimed again once Hevy answers: applied.
    assert (await process_event(_deps(sessionmaker, cipher, hevy_client), event_id)).status == (
        "applied"
    )


class _DisconnectedMeanwhile(HevyAccess):
    """Calls Hevy, then the user disconnects before the handler writes."""

    def __init__(self, inner: HevyAccess, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self.inner = inner
        self.sessionmaker = sessionmaker

    async def call[T](
        self, user_id: int, request: Callable[[HevyClient, SecretStr], Awaitable[T]]
    ) -> T:
        answer = await self.inner.call(user_id, request)
        async with self.sessionmaker.begin() as session:
            await HevyConnectionRepository(session, user_id).start_disconnect()
        return answer


@pytest.mark.parametrize(
    "case",
    ["hevy off", "invalid key", "key refused", "disconnecting", "disconnected meanwhile"],
)
async def test_hevy_off_a_paused_or_a_disconnecting_connection_is_ignored(
    case: str,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """A9, A29: nothing of the user's is written, and the event is `processed` as `ignored`;
    the incremental sync imports the workout once a key works. Hevy reached trainsync all the
    same (`last_webhook_at`), unless the connection is being removed."""
    status = {"invalid key": HevyStatus.INVALID, "disconnecting": HevyStatus.DISCONNECTING}
    key = "fake-hevy-key-nobody-has" if case == "key refused" else None
    await _connected(
        sessionmaker,
        cipher,
        fake_hevy,
        alice,
        1,
        status=status.get(case, HevyStatus.ACTIVE),
        key=key,
    )
    fake_hevy.account_number(1).workouts = {W1: _fake_workout(W1, _bench())}
    event_id = await _stored(sessionmaker, alice.id, W1)
    access = None
    if case == "disconnected meanwhile":
        access = _DisconnectedMeanwhile(
            HevyAccess(sessionmaker, cipher, hevy_client, enabled=True), sessionmaker
        )
    deps = _deps(sessionmaker, cipher, hevy_client, enabled=case != "hevy off", access=access)

    assert (await process_event(deps, event_id)).status == "ignored"

    assert await rows_of(sessionmaker, alice.id) == EMPTY
    assert (await _event(sessionmaker, event_id)).status == "processed"
    expected = None if case == "disconnecting" else RECEIVED
    assert await _last_webhook_at(sessionmaker, alice.id) == expected
    fetched = {"key refused": 1, "disconnected meanwhile": 1}.get(case, 0)
    assert _fetches(fake_hevy) == fetched


async def test_last_webhook_at_is_the_event_s_received_at_and_never_moves_back(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """Spec item 4: the worker sets it, from when the intake stored the event, not when the
    worker ran; an older event processed later leaves it; only the event's user's changes."""
    await _connected(sessionmaker, cipher, fake_hevy, alice, 1)
    await _connected(sessionmaker, cipher, fake_hevy, bob, 2)
    earlier, later = RECEIVED - timedelta(hours=1), RECEIVED + timedelta(minutes=30)
    events = [
        await _stored(sessionmaker, alice.id, W1, RECEIVED),
        await _stored(sessionmaker, alice.id, W2, earlier),
        await _stored(sessionmaker, alice.id, W3, later),
    ]
    deps = _deps(sessionmaker, cipher, hevy_client, clock=lambda: NOW + timedelta(hours=2))
    seen = []
    for event_id in events:
        assert (await process_event(deps, event_id)).status == "not_found"
        seen.append(await _last_webhook_at(sessionmaker, alice.id))

    assert seen == [RECEIVED, RECEIVED, later]
    assert await _last_webhook_at(sessionmaker, bob.id) is None


# ---------------------------------------------------------------- dead letters (ADR 0008)


@pytest.fixture
async def pool(integration_settings: Settings) -> Any:
    pool = create_arq_redis(integration_settings)
    yield pool
    await pool.aclose()


async def _queued(pool: ArqRedis) -> list[str]:
    return sorted(job.job_id or "" for job in await pool.queued_jobs())


async def _take(pool: ArqRedis, job_id: str) -> None:
    """Remove a queued job, as if a worker had picked it up."""
    await pool.zrem("arq:queue", job_id)
    await pool.delete(f"arq:job:{job_id}")


async def test_a_failing_fetch_ends_as_a_dead_letter_after_the_attempts_of_a_strava_event(
    app: FastAPI,
    pool: ArqRedis,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_settings: Settings,
    fake_hevy_client: httpx.AsyncClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """Spec acceptance row 4: Hevy answers 500 to every try. The job ends `failed` without
    raising, so arq does not try it again; the retry cron of ADR 0008 queues each attempt after
    its backoff, as for a Strava event, until `MAX_ATTEMPTS`; then it is a dead letter, counted
    in `/v1/sync/status` and never queued again. The breaker's threshold is above the attempts,
    so each one meets the outage itself (an open breaker would defer instead)."""
    await _connected(sessionmaker, cipher, fake_hevy, alice, 1)
    fake_hevy.account_number(1).workouts = {W1: _fake_workout(W1, _bench())}
    fake_hevy.update_config({"error_rate": 1.0})
    clock = ManualClock(NOW)
    settings = hevy_settings.model_copy(update={"hevy_breaker_failure_threshold": 1000})
    client = fake_backed_client(fake_hevy_client, settings, clock=clock)
    deps = _deps(sessionmaker, cipher, client, clock=clock)
    event_id = await _stored(sessionmaker, alice.id, W1)

    assert await process_webhook_event({CTX_KEY: _Worker(deps)}, event_id) == "failed"
    for _ in range(MAX_ATTEMPTS - 1):
        stored = await _event(sessionmaker, event_id)
        clock.now = next_retry_at(stored) - timedelta(seconds=1)
        assert (await retry_webhooks_once(sessionmaker, pool, clock.now))["retried"] == 0
        clock.now += timedelta(seconds=1)
        assert (await retry_webhooks_once(sessionmaker, pool, clock.now))["retried"] == 1
        job_id = retry_job_id(event_id, stored.attempts)
        assert await _queued(pool) == [job_id]
        await _take(pool, job_id)
        assert (await process_event(deps, event_id)).status == "failed"

    stored = await _event(sessionmaker, event_id)
    assert (stored.status, stored.attempts) == ("failed", MAX_ATTEMPTS)
    assert await retry_webhooks_once(sessionmaker, pool, clock.now + timedelta(days=1)) == {
        "retried": 0,
        "recovered": 0,
        "released": 0,
    }
    async with sessionmaker() as session:
        assert await WebhookEventRepository(session).count_dead() == 1
    async with signed_in(app, alice) as api:
        webhooks = (await api.get("/v1/sync/status")).json()["webhooks"]
    assert (webhooks["dead_letters"], webhooks["failed"]) == (1, 0)
    assert (
        _fetches(fake_hevy, "500") + _fetches(fake_hevy, "502") + _fetches(fake_hevy, "503")
        == MAX_ATTEMPTS * RetryPolicy().max_attempts
    )
    assert await rows_of(sessionmaker, alice.id) == EMPTY


# ---------------------------------------------------------------- writes, queue, logs


@contextmanager
def _statements(engine: AsyncEngine) -> Iterator[list[str]]:
    seen: list[str] = []

    def record(*args: Any) -> None:
        seen.append(args[2])  # (connection, cursor, statement, parameters, context, many)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


def _first(seen: list[str], *parts: str) -> int:
    """The first statement with every part; past the end when there is none."""
    return next(
        (i for i, statement in enumerate(seen) if all(p in statement for p in parts)), len(seen)
    )


async def test_the_handler_writes_under_lock_live_first_through_the_apply(
    engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """ADR 0040, "One user's Hevy writers take turns": `last_webhook_at` in a transaction of its
    own, which writes nothing else; then the workout's write, with the user's connection held
    exclusively before any workout row."""
    await _connected(sessionmaker, cipher, fake_hevy, alice, 1)
    fake_hevy.account_number(1).workouts = {W1: _fake_workout(W1, _bench())}
    event_id = await _stored(sessionmaker, alice.id, W1)

    with _statements(engine) as seen:
        outcome = await process_event(_deps(sessionmaker, cipher, hevy_client), event_id)

    assert outcome.status == "applied"
    touched = _first(seen, "UPDATE hevy_connections", "last_webhook_at")
    locked = _first(seen, "FROM hevy_connections", "FOR NO KEY UPDATE")
    assert touched < locked < _first(seen, "INSERT INTO workouts") < len(seen)
    assert locked < _first(seen, "FROM workouts", "FOR UPDATE") < len(seen)
    # The touch commits alone: nothing but the connection between it and its COMMIT.
    assert [s for s in seen[touched:locked] if "workout" in s.lower()] == []


async def test_sets_without_a_link_queue_the_template_sync_a_quarter_hour_later(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """A15 (P9.14 QA finding 4): the webhook is an events path, so it queues the template sync
    15 minutes late under its one job id; a workout whose sets all have a link queues none."""
    await _connected(sessionmaker, cipher, fake_hevy, alice, 1)
    squat = FakeExercise(1, SQUAT, [FakeSet(0, "normal", 100, 5)])
    fake_hevy.account_number(1).workouts = {
        W1: _fake_workout(W1, [*_bench(), squat]),
        W2: _fake_workout(W2, _bench()),
    }
    queue = _Queue()
    deps = _deps(sessionmaker, cipher, hevy_client, queue=queue)

    for workout_id in (W1, W2):
        event_id = await _stored(sessionmaker, alice.id, workout_id)
        assert (await process_event(deps, event_id)).status == "applied"

    assert queue.templates == [(alice.id, TEMPLATE_DEFER)]


def _capture() -> structlog.testing.LogCapture:
    captured = structlog.testing.LogCapture()
    structlog.configure(processors=[structlog.contextvars.merge_contextvars, captured])
    return captured


async def test_no_line_holds_a_title_a_note_or_the_secret(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """Design rules, "Logs": a delivery taken, fetched and applied, and one that PostgreSQL
    refuses (a NUL in its title: the database error's text holds the statement's parameters).
    The failure is logged by its type only; the job raises nothing for arq to log."""
    await _connected(sessionmaker, cipher, fake_hevy, alice, 1)
    words = ("Canary title of alice", "Canary note of alice")
    fake_hevy.account_number(1).workouts = {
        W1: _fake_workout(W1, _bench(), words[0], words[1]),
        W2: _fake_workout(W2, _bench(), f"{words[0]}\x00", words[1]),
    }
    async with signed_in(app, alice) as api:
        authorization = await new_secret(api)
    token = token_of(authorization)
    deps = _deps(sessionmaker, cipher, hevy_client)
    old = structlog.get_config()
    captured = _capture()
    try:
        for workout_id in (W1, W2):
            assert (await deliver(app, authorization, {"workoutId": workout_id})).status_code == 200
        first, second = await webhook_events(sessionmaker)
        assert await process_webhook_event({CTX_KEY: _Worker(deps)}, first.id) == "applied"
        assert await process_webhook_event({CTX_KEY: _Worker(deps)}, second.id) == "failed"
    finally:
        structlog.configure(**old)

    assert (await rows_of(sessionmaker, alice.id))["workouts"][0]["notes"] == "\n".join(words)
    (failed,) = [e for e in captured.entries if e["event"] == "webhook_failed"]
    assert (failed["log_level"], failed["source"], failed["event_id"]) == (
        "warning",
        "hevy",
        second.id,
    )
    assert str(failed["error"]).isidentifier()
    hashed = hashlib.sha256(token.encode()).hexdigest()
    for entry in captured.entries:
        shown = repr(entry)
        assert not [w for w in (*words, "Canary", token, hashed) if w in shown], entry


# ---------------------------------------------------------------- the worker (Linux only)


async def _run_worker(settings: Settings) -> None:
    """A burst worker as production builds it: the registered functions and `startup`. No job try
    may fail (a failed try is a lost job, P9.14 part 6), and none may defer: a burst worker waits
    for a deferred job."""
    worker = Worker(
        functions=WorkerSettings.functions,
        on_startup=WorkerSettings.on_startup,
        on_shutdown=WorkerSettings.on_shutdown,
        redis_settings=redis_settings(settings),
        ctx={"settings": settings},
        burst=True,
        poll_delay=0.01,
        handle_signals=False,
    )
    try:
        await worker.async_run()
    finally:
        await worker.close()
    assert worker.jobs_failed == 0


async def test_the_worker_hands_a_hevy_event_to_the_hevy_handler(
    app: FastAPI,
    hevy_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
) -> None:
    """Linux only: arq's `Worker.close` sends SIGUSR1. The worker's composition root puts the
    Hevy handler into `WorkerContext.webhook_handlers`: a delivery taken by the API is fetched
    from Hevy and applied by `process_webhook_event`. The connect's template sync and import run
    first, so every set of the workout has a link and nothing is queued late. The new workout's
    summary is queued by name and run by the same worker (P9.15, part 3): no bot token in the
    settings, so it goes through the `NullNotifier` after its claim."""
    await link_chat(sessionmaker, 4242, alice.id)
    async with signed_in(app, alice) as api:
        assert (await api.put("/v1/me/hevy", json={"api_key": KEY_1})).status_code == 201
        authorization = await new_secret(api)
    with run_fake_hevy(seed_workouts=0) as url:
        settings = hevy_settings.model_copy(update={"hevy_api_base_url": url})
        await _run_worker(settings)
        async with httpx.AsyncClient(base_url=url) as fake:
            added = await fake.post("/_control/workouts", json={"action": "add", "id": W1})
            assert added.status_code == 200, added.text
        assert (await deliver(app, authorization, {"workoutId": W1})).json() == {"status": "queued"}
        await _run_worker(settings)

    (stored,) = await webhook_events(sessionmaker)
    assert (stored.status, stored.attempts) == ("processed", 1)
    rows = await rows_of(sessionmaker, alice.id)
    assert [r["hevy_workout_id"] for r in rows["hevy_workouts"]] == [W1]
    assert await _last_webhook_at(sessionmaker, alice.id) == stored.received_at
    (workout_id,) = [w["id"] for w in rows["workouts"]]
    async with sessionmaker() as session:
        claims = (await session.execute(select(Notification.kind, Notification.object_id))).all()
    assert [tuple(c) for c in claims] == [("hevy_workout", workout_id)]
