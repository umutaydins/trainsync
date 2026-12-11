import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from arq import Retry
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_strava.config import FakeStravaConfig
from fake_strava.state import FakeStravaState
from tests.support.accounts import OWNER_ID
from tests.support.factories import create_athlete, strava_activity
from tests.support.strava import fake_backed_client
from trainsync.core.jobs import create_arq_redis
from trainsync.core.settings import Settings
from trainsync.integrations.strava.budget import Allowance, Priority, UnlimitedBudget
from trainsync.integrations.strava.errors import RateLimited, StravaAuthError, StravaUnavailable
from trainsync.integrations.strava.models import StravaActivity
from trainsync.modules.activities.models import Activity
from trainsync.modules.sync.backfill import STALE_AFTER, backfill, run_backfill
from trainsync.modules.sync.common import UNAVAILABLE_DEFER
from trainsync.modules.sync.context import CTX_KEY, ActivitySource, SyncDeps, WorkerContext
from trainsync.modules.sync.deauthorization import deauthorize
from trainsync.modules.sync.models import SyncRun

NOW = datetime(2026, 10, 17, 12, 7, tzinfo=UTC)
LIST_ENDPOINT = "GET /api/v3/athlete/activities"


@pytest.fixture
def fake_strava_config() -> FakeStravaConfig:
    return FakeStravaConfig(seed_activities=1000, rate_limit_15min=10_000, rate_limit_daily=100_000)


@pytest.fixture
def strava(
    fake_strava_client: httpx.AsyncClient,
    integration_settings: Settings,
    fake_strava_token: dict[str, Any],
) -> ActivitySource:
    return fake_backed_client(
        fake_strava_client, integration_settings, fake_strava_token["access_token"]
    )


def deps(
    sessionmaker: async_sessionmaker[AsyncSession],
    strava: ActivitySource,
    now: datetime = NOW,
) -> SyncDeps:
    return SyncDeps(sessionmaker, strava, UnlimitedBudget(), lambda: now)


async def _count(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    async with sessionmaker() as session:
        return await session.scalar(select(func.count()).select_from(Activity)) or 0


async def _runs(sessionmaker: async_sessionmaker[AsyncSession]) -> list[SyncRun]:
    async with sessionmaker() as session:
        return list((await session.scalars(select(SyncRun).order_by(SyncRun.id))).all())


def _list_calls(fake: FakeStravaState) -> int:
    return sum(fake.stats_json()["requests"].get(LIST_ENDPOINT, {}).values())


async def test_backfill_stores_everything_once(
    sessionmaker: async_sessionmaker[AsyncSession], strava: ActivitySource
) -> None:
    athlete_id = await create_athlete(sessionmaker)
    outcome = await run_backfill(deps(sessionmaker, strava), athlete_id)
    assert outcome.status == "succeeded"
    assert await _count(sessionmaker) == 1000
    (run,) = await _runs(sessionmaker)
    assert (run.kind, run.status, run.upserted) == ("backfill", "succeeded", 1000)
    assert run.finished_at is not None

    again = await run_backfill(deps(sessionmaker, strava), athlete_id)
    assert again.status == "succeeded"
    runs = await _runs(sessionmaker)
    assert [r.upserted for r in runs] == [1000, 0]
    assert await _count(sessionmaker) == 1000


async def test_a_long_backfill_yields_after_its_page_budget_and_resumes(
    sessionmaker: async_sessionmaker[AsyncSession], strava: ActivitySource
) -> None:
    """P8.3, ADR 0037: after BACKFILL_PAGES_PER_JOB pages the run pauses (the job re-queues
    itself behind other athletes' jobs) and the next run continues from the cursor."""
    athlete_id = await create_athlete(sessionmaker)
    sliced = SyncDeps(sessionmaker, strava, UnlimitedBudget(), lambda: NOW, 2)
    first = await run_backfill(sliced, athlete_id, per_page=200)
    assert first.status == "paused"
    assert 200 < await _count(sessionmaker) <= 400  # two pages (boundary second re-fetched)
    assert first.resume_at is not None
    assert first.resume_at - NOW < timedelta(seconds=5)  # soon: a yield, not a rate limit
    statuses = [first.status]
    while statuses[-1] == "paused":
        statuses.append((await run_backfill(sliced, athlete_id, per_page=200)).status)
    # Three slices of two pages each, then the rest: ~6 pages of 200 for 1000 activities.
    assert statuses[-1] == "succeeded"
    assert 3 <= len(statuses) <= 4
    assert await _count(sessionmaker) == 1000
    (run,) = await _runs(sessionmaker)
    assert (run.status, run.upserted) == ("succeeded", 1000)


@dataclass
class CrashAfter:
    """Forwards to the real client; the call after `pages` hangs (the worker 'dies' there)."""

    inner: ActivitySource
    pages: int
    calls: int = 0
    reached: asyncio.Event = field(default_factory=asyncio.Event)

    async def list_activities(self, athlete_id: int, **kwargs: Any) -> list[StravaActivity]:
        self.calls += 1
        if self.calls > self.pages:
            self.reached.set()
            await asyncio.Event().wait()
        return await self.inner.list_activities(athlete_id, **kwargs)


async def _wipe(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    async with sessionmaker.begin() as session:
        await session.execute(Activity.__table__.delete())
        await session.execute(SyncRun.__table__.delete())


async def test_cancelled_backfill_resumes_from_cursor(
    sessionmaker: async_sessionmaker[AsyncSession],
    strava: ActivitySource,
    fake_strava: FakeStravaState,
) -> None:
    athlete_id = await create_athlete(sessionmaker)
    # Pages a clean, uninterrupted backfill of the same data needs.
    await run_backfill(deps(sessionmaker, strava), athlete_id)
    pages_needed = _list_calls(fake_strava)
    await _wipe(sessionmaker)

    start = _list_calls(fake_strava)
    crashing = CrashAfter(strava, pages=3)
    task = asyncio.create_task(run_backfill(deps(sessionmaker, crashing), athlete_id))
    await asyncio.wait_for(crashing.reached.wait(), timeout=10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    (run,) = await _runs(sessionmaker)
    assert (run.status, run.pages) == ("paused", 3)
    assert 0 < await _count(sessionmaker) < 1000

    outcome = await run_backfill(deps(sessionmaker, strava), athlete_id)
    assert outcome.status == "succeeded"
    assert outcome.run_id == run.id  # resumed the same run, not a new one
    assert await _count(sessionmaker) == 1000
    fetched = _list_calls(fake_strava) - start
    assert pages_needed <= fetched <= pages_needed + 1


async def test_stale_running_run_is_taken_over_live_one_is_not(
    sessionmaker: async_sessionmaker[AsyncSession], strava: ActivitySource
) -> None:
    """A hard crash leaves the run `running`; it is resumed once its heartbeat is stale."""
    athlete_id = await create_athlete(sessionmaker)
    crashing = CrashAfter(strava, pages=2)
    task = asyncio.create_task(run_backfill(deps(sessionmaker, crashing), athlete_id))
    await asyncio.wait_for(crashing.reached.wait(), timeout=10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    async with sessionmaker.begin() as session:  # simulate SIGKILL: no chance to pause
        await session.execute(update(SyncRun).values(status="running"))

    live = await run_backfill(
        deps(sessionmaker, strava, now=NOW + timedelta(minutes=1)), athlete_id
    )
    assert live.status == "already_running"
    later = NOW + STALE_AFTER + timedelta(seconds=1)
    resumed = await run_backfill(deps(sessionmaker, strava, now=later), athlete_id)
    assert resumed.status == "succeeded"
    assert await _count(sessionmaker) == 1000


async def test_activities_sharing_start_date_across_page_boundary(
    sessionmaker: async_sessionmaker[AsyncSession],
    strava: ActivitySource,
    fake_strava: FakeStravaState,
) -> None:
    for activity_id in list(fake_strava.activities):
        del fake_strava.activities[activity_id]
    tie = datetime(2025, 6, 1, 7, 0, tzinfo=UTC)
    # With per_page=3 the first page ends in the middle of the two activities at `tie`.
    dates = [
        tie + timedelta(hours=2),
        tie + timedelta(hours=1),
        tie,
        tie,
        tie - timedelta(days=1),
        tie - timedelta(days=2),
    ]
    for n, start in enumerate(dates, start=1):
        fake_strava.apply_change(
            "create", athlete_id=None, activity_id=n, fields={"start_date": start.isoformat()}
        )
    athlete_id = await create_athlete(sessionmaker)
    outcome = await run_backfill(deps(sessionmaker, strava), athlete_id, per_page=3)
    assert outcome.status == "succeeded"
    async with sessionmaker() as session:
        stored = set((await session.scalars(select(Activity.strava_activity_id))).all())
    assert stored == set(range(1, 7))


@dataclass
class Scripted:
    """Raises the given exception on the first call."""

    error: Exception

    async def list_activities(self, athlete_id: int, **kwargs: Any) -> list[StravaActivity]:
        raise self.error


async def test_rate_limited_pauses_and_job_is_deferred_to_reset(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    athlete_id = await create_athlete(sessionmaker)
    reset_at = datetime(2026, 10, 17, 12, 15, tzinfo=UTC)
    stub = Scripted(RateLimited(reset_at=reset_at))
    context = SimpleNamespace(sync_deps=lambda: deps(sessionmaker, stub), clock=lambda: NOW)
    with pytest.raises(Retry) as exc_info:
        await backfill({CTX_KEY: context}, athlete_id)
    defer_ms = exc_info.value.defer_score
    assert defer_ms is not None
    assert abs(defer_ms / 1000 - (reset_at - NOW).total_seconds()) <= 2
    (run,) = await _runs(sessionmaker)
    assert run.status == "paused"


async def test_strava_unavailable_pauses_instead_of_failing(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    athlete_id = await create_athlete(sessionmaker)
    stub = Scripted(StravaUnavailable("/athlete/activities: 503"))
    outcome = await run_backfill(deps(sessionmaker, stub), athlete_id)
    assert outcome.status == "paused"
    assert outcome.resume_at == NOW + UNAVAILABLE_DEFER
    (run,) = await _runs(sessionmaker)
    assert run.status == "paused"


class DenyLow:
    async def allow(self, priority: Priority) -> Allowance:
        return Allowance(priority == "high", NOW + timedelta(minutes=8))


async def test_budget_denial_pauses_before_calling_strava(
    sessionmaker: async_sessionmaker[AsyncSession],
    strava: ActivitySource,
    fake_strava: FakeStravaState,
) -> None:
    athlete_id = await create_athlete(sessionmaker)
    before = _list_calls(fake_strava)
    outcome = await run_backfill(SyncDeps(sessionmaker, strava, DenyLow(), lambda: NOW), athlete_id)
    assert outcome.status == "paused"
    assert outcome.resume_at == NOW + timedelta(minutes=8)
    assert _list_calls(fake_strava) == before


async def test_auth_error_fails_run_without_raising(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    athlete_id = await create_athlete(sessionmaker)
    outcome = await run_backfill(
        deps(sessionmaker, Scripted(StravaAuthError("revoked"))), athlete_id
    )
    assert outcome.status == "failed"
    (run,) = await _runs(sessionmaker)
    assert run.status == "failed"
    assert run.error is not None
    assert "StravaAuthError" in run.error


async def test_unexpected_error_fails_run_and_reraises(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    athlete_id = await create_athlete(sessionmaker)
    with pytest.raises(ValueError, match="boom"):
        await run_backfill(deps(sessionmaker, Scripted(ValueError("boom"))), athlete_id)
    (run,) = await _runs(sessionmaker)
    assert (run.status, run.error) == ("failed", "ValueError: boom")


async def test_inactive_athlete_is_skipped(
    sessionmaker: async_sessionmaker[AsyncSession], strava: ActivitySource
) -> None:
    athlete_id = await create_athlete(sessionmaker, active=False)
    assert (await run_backfill(deps(sessionmaker, strava), athlete_id)).status == "skipped"
    assert await _runs(sessionmaker) == []


@dataclass
class DeauthorizeDuringFetch:
    """The athlete revokes access while a page is in flight."""

    inner: ActivitySource
    sessionmaker: async_sessionmaker[AsyncSession]

    async def list_activities(self, athlete_id: int, **kwargs: Any) -> list[StravaActivity]:
        page = await self.inner.list_activities(athlete_id, **kwargs)
        async with self.sessionmaker.begin() as session:
            await deauthorize(session, athlete_id)
        return page


async def test_deauthorization_mid_backfill_writes_nothing_back(
    sessionmaker: async_sessionmaker[AsyncSession], strava: ActivitySource
) -> None:
    athlete_id = await create_athlete(sessionmaker)
    source = DeauthorizeDuringFetch(strava, sessionmaker)
    outcome = await run_backfill(deps(sessionmaker, source), athlete_id)
    assert outcome.status == "skipped"
    assert await _count(sessionmaker) == 0
    (run,) = await _runs(sessionmaker)
    assert (run.status, run.pages, run.error) == ("failed", 0, "athlete deauthorized during sync")


@dataclass
class _OnePage:
    """One page of these activities, then none."""

    page: list[StravaActivity]
    calls: int = 0

    async def list_activities(self, athlete_id: int, **kwargs: Any) -> list[StravaActivity]:
        self.calls += 1
        return self.page if self.calls == 1 else []


async def test_a_page_s_strength_activities_go_to_the_hevy_match_after_its_commit(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """P9.15 spec item 7 (A11): after a page commits, `on_strength_upserted` gets the user and
    the Strava ids of its `WeightTraining`, `Workout` and `Crossfit` activities; a page without
    one calls nothing. The incremental sync stores its pages through the same `store_page`."""
    athlete_id = await create_athlete(sessionmaker)
    other = await create_athlete(sessionmaker, 1002)
    page = [
        strava_activity(1, sport_type="WeightTraining"),
        strava_activity(2),
        strava_activity(3, sport_type="Crossfit"),
        strava_activity(4, sport_type="Workout"),
    ]
    seen: list[tuple[int, list[int], set[int]]] = []

    async def record(user_id: int, ids: Any) -> None:
        async with sessionmaker() as session:  # another session sees only what was committed
            stored = set(await session.scalars(select(Activity.strava_activity_id)))
        seen.append((user_id, list(ids), stored))

    for athlete, activities in ((athlete_id, page), (other, [strava_activity(5)])):
        sync = SyncDeps(
            sessionmaker, _OnePage(activities), UnlimitedBudget(), lambda: NOW, None, record
        )
        assert (await run_backfill(sync, athlete)).status == "succeeded"

    assert seen == [(OWNER_ID, [1, 3, 4], {1, 2, 3, 4})]


async def test_the_worker_s_sync_queues_the_hevy_match_by_name(
    sessionmaker: async_sessionmaker[AsyncSession], integration_settings: Settings
) -> None:
    """`WorkerContext.sync_deps()` wires the callback to `hevy_match_activities`, queued by name
    with the user and the ids, and no fixed job id: `sync` imports nothing of `hevy`."""
    athlete_id = await create_athlete(sessionmaker)
    pool = create_arq_redis(integration_settings)
    context = WorkerContext(
        settings=integration_settings,
        engine=None,  # type: ignore[arg-type]
        sessionmaker=sessionmaker,
        redis=pool,
        strava=_OnePage([strava_activity(7, sport_type="WeightTraining")]),  # type: ignore[arg-type]
        tokens=None,  # type: ignore[arg-type]
        budget=UnlimitedBudget(),
        clock=lambda: NOW,
        sleep=None,  # type: ignore[arg-type]
        exit_stack=None,  # type: ignore[arg-type]
    )
    try:
        assert await backfill({CTX_KEY: context}, athlete_id) == "succeeded"
        jobs = [(j.function, tuple(j.args)) for j in await pool.queued_jobs()]
    finally:
        await pool.aclose()

    assert jobs == [("hevy_match_activities", (OWNER_ID, [7]))]
