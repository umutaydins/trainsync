"""P3.3: webhook events end in the correct final state regardless of duplicates or ordering.

fake_strava delivers its webhooks straight into the in-process trainsync app (ASGI transport);
`drain` then plays the worker, processing pending events in arrival order.
"""

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import structlog
from arq import Retry
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from prometheus_client import REGISTRY
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_strava.app import create_app as create_fake_strava
from fake_strava.clock import FakeClock
from fake_strava.config import FakeStravaConfig
from fake_strava.state import FakeStravaState
from tests.support import fake_webhooks
from tests.support.factories import create_athlete, strava_activity
from tests.support.fake_webhooks import activity_event
from tests.support.strava import fake_backed_client
from trainsync.core.clock import utc_now
from trainsync.core.crypto import TokenCipher
from trainsync.core.metrics import HEVY_WEBHOOK_ASPECT
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.integrations.strava.budget import RateBudget
from trainsync.integrations.strava.errors import CircuitOpen, StravaAuthError
from trainsync.integrations.strava.models import StravaActivity
from trainsync.integrations.strava.ratelimit import parse_rate_limit
from trainsync.modules.activities.models import Activity
from trainsync.modules.activities.repository import ActivityRepository
from trainsync.modules.strava.models import Athlete, OAuthToken
from trainsync.modules.strava.token_repository import SqlTokenStore, Tokens
from trainsync.modules.sync.backfill import run_backfill
from trainsync.modules.sync.context import CTX_KEY, SyncDeps
from trainsync.modules.sync.models import WebhookEvent, WebhookSource
from trainsync.modules.sync.webhook_repository import WebhookEventRepository
from trainsync.modules.sync.webhooks import WebhookDeps, process_event, process_webhook_event

TARGET = "http://api/webhooks/strava"
SUBSCRIPTION = 999  # matches the test settings
GET_ACTIVITY = "GET /api/v3/activities/{activity_id}"


@pytest.fixture
async def api_app(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(integration_settings)
    async with LifespanManager(app):
        yield app


@pytest.fixture
def fake_strava_app(api_app: FastAPI, fake_clock: FakeClock) -> FastAPI:
    config = FakeStravaConfig(
        seed_activities=5,
        webhook_subscription_id=SUBSCRIPTION,
        rate_limit_15min=10_000,
        rate_limit_daily=100_000,
    )
    return create_fake_strava(config, fake_clock, httpx.ASGITransport(app=api_app))


@dataclass
class World:
    deps: WebhookDeps
    athlete_id: int
    fake: FakeStravaState
    fake_client: httpx.AsyncClient
    sessionmaker: async_sessionmaker[AsyncSession]

    async def drain(self) -> list[str]:
        async with self.sessionmaker() as session:
            ids = (
                await session.scalars(
                    select(WebhookEvent.id)
                    .where(WebhookEvent.status == "pending")
                    .order_by(WebhookEvent.id)
                )
            ).all()
        return [(await process_event(self.deps, event_id)).status for event_id in ids]

    def fetches(self) -> int:
        return sum(self.fake.stats_json()["requests"].get(GET_ACTIVITY, {}).values())

    async def row(self, strava_activity_id: int) -> Activity | None:
        async with self.sessionmaker() as session:
            return await session.scalar(
                select(Activity).where(Activity.strava_activity_id == strava_activity_id)
            )

    def event(self, activity_id: int, aspect: Any, offset: int = 0, **updates: Any) -> Any:
        return activity_event(
            activity_id,
            aspect,
            owner_id=self.fake.default_athlete_id,
            subscription_id=SUBSCRIPTION,
            event_time=1_760_000_000 + offset,
            updates=updates,
        )


@pytest.fixture
async def world(
    sessionmaker: async_sessionmaker[AsyncSession],
    fake_strava: FakeStravaState,
    fake_strava_client: httpx.AsyncClient,
    fake_strava_token: dict[str, Any],
    integration_settings: Settings,
) -> World:
    athlete_id = await create_athlete(sessionmaker, fake_strava.default_athlete_id)
    strava = fake_backed_client(
        fake_strava_client, integration_settings, fake_strava_token["access_token"]
    )
    return World(
        WebhookDeps(sessionmaker, strava, utc_now),
        athlete_id,
        fake_strava,
        fake_strava_client,
        sessionmaker,
    )


async def _statuses(sessionmaker: async_sessionmaker[AsyncSession]) -> list[str]:
    async with sessionmaker() as session:
        return list((await session.scalars(select(WebhookEvent.status))).all())


async def test_out_of_order_lifecycle_of_a_new_activity_leaves_nothing_visible(
    world: World,
) -> None:
    scenario = await fake_webhooks.activity_lifecycle(world.fake_client, TARGET, out_of_order=True)
    assert scenario.report.delivered == 3
    assert scenario.activity_id is not None
    await world.drain()
    # Never seen alive by us (Strava already deleted it when we fetched): nothing to show.
    row = await world.row(scenario.activity_id)
    assert row is None or row.deleted_at is not None
    assert set(await _statuses(world.sessionmaker)) == {"processed"}


async def test_out_of_order_update_and_delete_of_a_synced_activity_soft_deletes(
    world: World,
) -> None:
    created = await fake_webhooks.activity_lifecycle(world.fake_client, TARGET, delete=False)
    activity_id = created.activity_id
    assert activity_id is not None
    await world.drain()
    assert (row := await world.row(activity_id)) is not None
    assert row.deleted_at is None

    # The athlete renames, then deletes; Strava delivers delete first.
    response = await world.fake_client.post(
        "/_control/activities", json={"action": "delete", "id": activity_id}
    )
    response.raise_for_status()
    events = [
        world.event(activity_id, "update", 10, title="x"),
        world.event(activity_id, "delete", 11),
    ]
    report = await fake_webhooks.fire(world.fake_client, TARGET, events, mode="out_of_order")
    assert [d.event.aspect_type for d in report.deliveries] == ["delete", "update"]
    await world.drain()

    row = await world.row(activity_id)
    assert row is not None
    assert row.deleted_at is not None


async def test_create_and_update_in_reverse_order_end_with_latest_title(world: World) -> None:
    scenario = await fake_webhooks.activity_lifecycle(
        world.fake_client, TARGET, delete=False, out_of_order=True, title="Tempo 3x10'"
    )
    assert [d.event.aspect_type for d in scenario.report.deliveries] == ["update", "create"]
    assert scenario.activity_id is not None
    assert await world.drain() == ["upserted", "upserted"]
    row = await world.row(scenario.activity_id)
    assert row is not None
    assert (row.name, row.deleted_at) == ("Tempo 3x10'", None)


async def test_duplicate_deliveries_are_processed_once(world: World) -> None:
    activity_id = next(iter(world.fake.activities))
    event = world.event(activity_id, "update", title="dup")
    report = await fake_webhooks.fire(
        world.fake_client, TARGET, [event], mode="duplicate", duplicates=5
    )
    assert report.delivered == 5
    before = world.fetches()
    assert await world.drain() == ["upserted"]
    assert world.fetches() - before == 1
    assert await _statuses(world.sessionmaker) == ["processed"]
    assert await world.drain() == []


async def test_deauthorization_removes_tokens_and_data(
    world: World, integration_settings: Settings
) -> None:
    store = SqlTokenStore(world.sessionmaker, TokenCipher.from_settings(integration_settings))
    await store.save(
        world.athlete_id, Tokens("a", "r", datetime.now(UTC) + timedelta(hours=1), "read")
    )
    async with world.sessionmaker.begin() as session:
        await ActivityRepository(session).upsert_many(
            world.athlete_id, [strava_activity(i) for i in range(1, 11)]
        )

    report = await fake_webhooks.deauthorize(world.fake_client, TARGET)
    assert report.report.delivered == 1
    assert await world.drain() == ["deauthorized"]

    async with world.sessionmaker() as session:
        athlete = await session.get(Athlete, world.athlete_id)
        assert athlete is not None
        assert athlete.active is False
        assert await session.scalar(select(func.count()).select_from(OAuthToken)) == 0
        assert await session.scalar(select(func.count()).select_from(Activity)) == 0

    # Later events for this athlete are processed without fetching anything.
    activity_id = next(iter(world.fake.activities))
    before = world.fetches()
    await fake_webhooks.fire(world.fake_client, TARGET, [world.event(activity_id, "create", 20)])
    assert await world.drain() == ["ignored"]
    assert world.fetches() == before
    assert await world.row(activity_id) is None


async def test_unknown_owner_is_processed_and_ignored(world: World) -> None:
    event = world.event(1, "create").model_copy(update={"owner_id": 424242})
    await fake_webhooks.fire(world.fake_client, TARGET, [event])
    assert await world.drain() == ["ignored"]
    assert await _statuses(world.sessionmaker) == ["processed"]


async def test_webhook_fetch_runs_while_backfill_is_paused_by_budget(
    world: World,
    redis: Redis,
    fake_strava_client: httpx.AsyncClient,
    fake_strava_token: dict[str, Any],
    integration_settings: Settings,
) -> None:
    budget = RateBudget(redis)
    await budget.record(
        parse_rate_limit({"X-RateLimit-Limit": "100,1000", "X-RateLimit-Usage": "85,100"})
        or pytest.fail("bad headers")
    )
    strava = fake_backed_client(
        fake_strava_client, integration_settings, fake_strava_token["access_token"], budget=budget
    )
    paused = await run_backfill(
        SyncDeps(world.sessionmaker, strava, budget, utc_now), world.athlete_id
    )
    assert paused.status == "paused"

    activity_id = next(iter(world.fake.activities))
    await fake_webhooks.fire(world.fake_client, TARGET, [world.event(activity_id, "update")])
    deps = WebhookDeps(world.sessionmaker, strava, utc_now)
    async with world.sessionmaker() as session:
        event_id = await session.scalar(select(WebhookEvent.id))
    assert event_id is not None
    assert (await process_event(deps, event_id)).status == "upserted"
    assert await world.row(activity_id) is not None


@dataclass
class Raising:
    error: Exception

    async def get_activity(self, athlete_id: int, activity_id: int, **_: Any) -> StravaActivity:
        raise self.error


async def _one_event(world: World) -> int:
    activity_id = next(iter(world.fake.activities))
    await fake_webhooks.fire(world.fake_client, TARGET, [world.event(activity_id, "update")])
    async with world.sessionmaker() as session:
        event_id = await session.scalar(select(WebhookEvent.id))
    assert event_id is not None
    return event_id


async def test_open_circuit_puts_event_back_to_pending_and_defers_the_job(world: World) -> None:
    event_id = await _one_event(world)
    retry_at = datetime.now(UTC) + timedelta(seconds=30)
    deps = WebhookDeps(world.sessionmaker, Raising(CircuitOpen(retry_at)), utc_now)
    context = SimpleContext(deps)
    with pytest.raises(Retry) as exc_info:
        await process_webhook_event({CTX_KEY: context}, event_id)
    assert exc_info.value.defer_score is not None
    assert 29 <= exc_info.value.defer_score / 1000 <= 33
    async with world.sessionmaker() as session:
        event = await session.get(WebhookEvent, event_id)
        assert event is not None
        assert (event.status, event.attempts) == ("pending", 1)


async def test_other_errors_mark_the_event_failed(world: World) -> None:
    event_id = await _one_event(world)
    deps = WebhookDeps(world.sessionmaker, Raising(StravaAuthError("revoked")), utc_now)
    assert (await process_event(deps, event_id)).status == "failed"
    assert await _statuses(world.sessionmaker) == ["failed"]
    # A processed event cannot be claimed again.
    assert (await process_event(world.deps, event_id)).status == "upserted"
    assert (await process_event(world.deps, event_id)).status == "skipped"


async def test_an_event_of_a_source_without_a_handler_is_processed_as_ignored(
    world: World,
) -> None:
    """P9.15: an event of another source than Strava is not read as a Strava event. Until a
    handler for its source exists it is processed with the outcome `ignored`, counted under its
    own aspect, and nothing is fetched."""
    async with world.sessionmaker.begin() as session:
        event_id = await WebhookEventRepository(session).insert_new(
            "hevy-event-1", {"user_id": 1, "workout_id": "workout-1"}, source=WebhookSource.HEVY
        )
    assert event_id is not None
    deps = WebhookDeps(world.sessionmaker, Raising(StravaAuthError("never asked")), utc_now)
    labels = {"aspect": HEVY_WEBHOOK_ASPECT, "status": "ignored"}
    before = REGISTRY.get_sample_value("webhook_events_total", labels) or 0.0
    assert (await process_event(deps, event_id)).status == "ignored"
    async with world.sessionmaker() as session:
        event = await session.get(WebhookEvent, event_id)
        assert event is not None
        assert (event.source, event.status, event.attempts) == ("hevy", "processed", 1)
        assert event.processed_at is not None
    assert (REGISTRY.get_sample_value("webhook_events_total", labels) or 0.0) - before == 1
    assert (await process_event(deps, event_id)).status == "skipped"


@dataclass
class Handler:
    """A source's handler (P9.15): records what it is handed and answers `answer`, or raises."""

    answer: tuple[str, datetime | None] = ("applied", None)
    error: Exception | None = None
    calls: list[tuple[dict[str, Any], datetime]] = field(default_factory=list)

    async def __call__(
        self, payload: Mapping[str, object], received_at: datetime
    ) -> tuple[str, datetime | None]:
        self.calls.append((dict(payload), received_at))
        if self.error is not None:
            raise self.error
        return self.answer


async def _hevy_event(world: World) -> int:
    async with world.sessionmaker.begin() as session:
        event_id = await WebhookEventRepository(session).insert_new(
            "hevy-event-1", {"user_id": 1, "workout_id": "workout-1"}, source=WebhookSource.HEVY
        )
    assert event_id is not None
    return event_id


def _hevy_deps(world: World, handler: Handler) -> WebhookDeps:
    return WebhookDeps(
        world.sessionmaker,
        Raising(StravaAuthError("never asked")),
        utc_now,
        handlers={WebhookSource.HEVY: handler},
    )


def _hevy_count(status: str) -> float:
    labels = {"aspect": HEVY_WEBHOOK_ASPECT, "status": status}
    return REGISTRY.get_sample_value("webhook_events_total", labels) or 0.0


async def test_an_event_is_handed_to_the_handler_of_its_source(world: World) -> None:
    """P9.15, ADR 0040 "Webhook": `sync` keeps the claim, the status and the metric, and hands
    the event's payload and the time it was received to its source's handler; the handler's
    outcome is the event's."""
    event_id = await _hevy_event(world)
    handler = Handler(("applied", None))
    before = _hevy_count("applied")
    with structlog.testing.capture_logs() as entries:
        assert (await process_event(_hevy_deps(world, handler), event_id)).status == "applied"
    async with world.sessionmaker() as session:
        event = await session.get(WebhookEvent, event_id)
        assert event is not None
        assert (event.status, event.attempts) == ("processed", 1)
        assert handler.calls == [({"user_id": 1, "workout_id": "workout-1"}, event.received_at)]
    assert _hevy_count("applied") - before == 1
    (line,) = [e for e in entries if e["event"] == "webhook_processed"]
    assert {k: v for k, v in line.items() if k != "event"} == {
        "log_level": "info",
        "event_id": event_id,
        "outcome": "applied",
        "source": "hevy",
    }
    assert (await process_event(_hevy_deps(world, handler), event_id)).status == "skipped"
    assert len(handler.calls) == 1


async def test_a_handler_s_deferral_puts_the_event_back_to_pending_and_defers_the_job(
    world: World,
) -> None:
    event_id = await _hevy_event(world)
    retry_at = datetime.now(UTC) + timedelta(seconds=30)
    context = SimpleContext(_hevy_deps(world, Handler(("deferred", retry_at))))
    with structlog.testing.capture_logs() as entries, pytest.raises(Retry) as exc_info:
        await process_webhook_event({CTX_KEY: context}, event_id)
    assert exc_info.value.defer_score is not None
    assert 29 <= exc_info.value.defer_score / 1000 <= 33
    async with world.sessionmaker() as session:
        event = await session.get(WebhookEvent, event_id)
        assert event is not None
        assert (event.status, event.attempts) == ("pending", 1)
    (line,) = [e for e in entries if e["event"] == "webhook_deferred"]
    assert (line["source"], line["resume_at"]) == ("hevy", retry_at)


async def test_a_handler_s_error_fails_the_event_and_its_line_holds_only_the_type(
    world: World,
) -> None:
    """The retry cron of ADR 0008 tries a failed event again; the job itself raises nothing, so
    arq does not. The error's text can hold what a provider sent or a statement's parameters
    (design rules, "Logs"): the line names its type only."""
    event_id = await _hevy_event(world)
    handler = Handler(error=RuntimeError("canary text of a workout"))
    context = SimpleContext(_hevy_deps(world, handler))
    with structlog.testing.capture_logs() as entries:
        assert await process_webhook_event({CTX_KEY: context}, event_id) == "failed"
    async with world.sessionmaker() as session:
        event = await session.get(WebhookEvent, event_id)
        assert event is not None
        assert (event.status, event.attempts) == ("failed", 1)
    (line,) = [e for e in entries if e["event"] == "webhook_failed"]
    assert {k: v for k, v in line.items() if k != "event"} == {
        "log_level": "warning",
        "event_id": event_id,
        "source": "hevy",
        "attempts": 1,
        "error": "RuntimeError",
    }
    assert not [e for e in entries if "canary" in repr(e)]


async def test_the_lines_of_a_strava_event_name_their_source(world: World) -> None:
    event = world.event(1, "create").model_copy(update={"owner_id": 424242})
    await fake_webhooks.fire(world.fake_client, TARGET, [event])
    with structlog.testing.capture_logs() as entries:
        assert await world.drain() == ["ignored"]
    (line,) = [e for e in entries if e["event"] == "webhook_processed"]
    assert (line["source"], line["outcome"]) == ("strava", "ignored")


async def test_a_strava_event_s_failed_line_holds_the_error_s_type_only(world: World) -> None:
    """P9.15, A31 (design rules, "Logs"): a database error's text holds the statement's
    parameters, here the name of an activity that PostgreSQL refuses (a NUL in it). The line
    that fails the event names the error's type only, for a Strava event as for a handler's."""
    name = "Canary name of an activity"
    activity_id = next(iter(world.fake.activities))
    world.fake.activities[activity_id].name = f"{name}\x00"
    event_id = await _one_event(world)
    with structlog.testing.capture_logs() as entries:
        assert (await process_event(world.deps, event_id)).status == "failed"
    assert await world.row(activity_id) is None
    (line,) = [e for e in entries if e["event"] == "webhook_failed"]
    assert not [e for e in entries if "Canary" in repr(e)]
    error = line.pop("error")
    assert str(error).isidentifier(), error
    assert line == {
        "event": "webhook_failed",
        "log_level": "warning",
        "event_id": event_id,
        "source": "strava",
        "attempts": 1,
    }


@dataclass
class SimpleContext:
    """The parts of WorkerContext the webhook job uses."""

    deps: WebhookDeps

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

    @property
    def redis(self) -> Any:
        return None  # only used to enqueue notifications after a `create`, not reached here
