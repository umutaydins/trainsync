"""Failure mode: Hevy's rate limit near and exceeded (P9.14 spec item 10; ADR 0040, "Budget").

Near: the first import, at low priority, stops at 80 % of the shared budget and defers to the end
of the window, while another user's incremental sync, at high priority, still gets its request in
the same window. Exceeded: a 429 from Hevy closes the window for both priorities until it ends;
both jobs defer to that moment without another request, and both finish after it.

The jobs share one client behind one `HevyBudget` in Redis, as the jobs of one worker do. fake_hevy,
the budget and the jobs share one fake clock, so 5-minute windows pass at once. The jobs are called
as the worker calls them: a deferral is arq's `Retry`, which puts the job back for `defer_score`
ms."""

from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from arq import Retry
from redis.asyncio import Redis
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_hevy.config import FakeHevyConfig
from fake_hevy.state import EPOCH, FakeHevyState
from fake_strava.clock import FakeClock
from tests.conftest import FAKE_HEVY_BASE_URL
from tests.fault.helpers import EVENTS, hevy_calls, job_outcome
from tests.support.accounts import Account, create_user
from tests.support.hevy import Recorder, fake_backed_client
from tests.support.hevy_connections import KEY_1, KEY_2, connect_hevy, connection_of
from tests.support.hevy_links import SummaryQueue, job_ctx
from tests.support.hevy_workouts import rows_of
from trainsync.core.crypto import TokenCipher
from trainsync.core.settings import Settings
from trainsync.integrations.hevy.budget import HevyBudget, window_end
from trainsync.integrations.hevy.client import HevyClient
from trainsync.modules.hevy.models import HevyConnection
from trainsync.modules.hevy.tasks import hevy_backfill, hevy_sync, hevy_sync_templates

SEED_WORKOUTS = 200  # and one deleted workout: 201 events, 10 a page
PAGES = 21
# `HEVY_REQUESTS_PER_5MIN` of the first test: the import stops at 16 requests a window.
SMALL_BUDGET = 20
LOW_SHARE = 16
# A second after the window ends: where arq puts a deferred job back.
MARGIN = timedelta(seconds=1)


@pytest.fixture
def fake_hevy_config() -> FakeHevyConfig:
    return FakeHevyConfig(seed_workouts=SEED_WORKOUTS)


def _budgeted(
    fake_hevy_client: httpx.AsyncClient, settings: Settings, budget: HevyBudget, clock: FakeClock
) -> HevyClient:
    """The client every job of the test shares, behind one budget."""
    return HevyClient(
        fake_hevy_client,
        settings.model_copy(update={"hevy_api_base_url": FAKE_HEVY_BASE_URL}),
        budget,
        clock=clock.now,
        sleep=Recorder().sleep,
    )


async def _connected(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    links_client: HevyClient,
    fake_hevy: FakeHevyState,
    user: Account,
    number: int,
) -> None:
    """The user on the fake's `number`-th account, with the links of a template sync (made
    outside the budget under test)."""
    await connect_hevy(
        sessionmaker,
        cipher,
        user.id,
        hevy_user_id=fake_hevy.account_number(number).id,
        key=KEY_1 if number == 1 else KEY_2,
    )
    ctx = job_ctx(sessionmaker, cipher, links_client, f"hevy-templates:{user.id}")
    assert await hevy_sync_templates(ctx, user.id) == "synced"


async def _imported_already(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, at: datetime
) -> None:
    """The state a finished first import leaves, without importing: the sync reads from `at`."""
    async with sessionmaker.begin() as session:
        await session.execute(
            update(HevyConnection)
            .where(HevyConnection.user_id == user_id)
            .values(
                backfill_started_at=at,
                backfill_cursor={"page": 1, "page_count": 1},
                backfill_finished_at=at,
                events_since=at,
                last_synced_at=at,
            )
        )


async def _hevy_ids(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> set[object]:
    return {r["hevy_workout_id"] for r in (await rows_of(sessionmaker, user_id))["hevy_workouts"]}


async def _cursor(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int
) -> dict[str, Any] | None:
    connection = await connection_of(sessionmaker, user_id)
    assert connection is not None
    return connection.backfill_cursor


def _deferred_until(outcome: str | Retry, clock: FakeClock) -> datetime:
    """Where arq puts a deferred job back."""
    assert isinstance(outcome, Retry), outcome
    return clock.now() + timedelta(milliseconds=outcome.defer_score or 0)


async def _add_workout(fake_hevy_client: httpx.AsyncClient, account: int) -> str:
    """A workout saved in the Hevy app now; its id."""
    change = {"action": "add", "account": account, "title": "Saved at Hevy"}
    added = await fake_hevy_client.post("/_control/workouts", json=change)
    assert added.status_code == 200, added.text
    workout_id: str = added.json()["id"]
    return workout_id


async def test_the_import_pauses_at_the_budget_while_another_user_s_sync_runs(
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    cipher: TokenCipher,
    hevy_settings: Settings,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    fake_clock: FakeClock,
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    links = fake_backed_client(fake_hevy_client, hevy_settings, clock=fake_clock.now)
    await _connected(sessionmaker, cipher, links, fake_hevy, alice, 1)
    await _connected(sessionmaker, cipher, links, fake_hevy, bob, 2)
    await _imported_already(sessionmaker, bob.id, fake_clock.now())
    hevy = _budgeted(
        fake_hevy_client, hevy_settings, HevyBudget(redis, SMALL_BUDGET, fake_clock.now), fake_clock
    )

    def ctx(user: Account, job: str, **kwargs: Any) -> dict[str, Any]:
        return job_ctx(
            sessionmaker, cipher, hevy, f"{job}:{user.id}", clock=fake_clock.now, **kwargs
        )

    end = window_end(fake_clock.now())
    # The import reads 16 pages in this window and defers to its end, the pages applied kept.
    first = await job_outcome(hevy_backfill(ctx(alice, "hevy-backfill"), alice.id))
    assert _deferred_until(first, fake_clock) == end + MARGIN
    assert hevy_calls(fake_hevy, EVENTS) == LOW_SHARE
    assert await _cursor(sessionmaker, alice.id) == {"page": LOW_SHARE, "page_count": PAGES}
    read = fake_hevy.events(fake_hevy.account_number(1), EPOCH)[: 10 * LOW_SHARE]
    assert await _hevy_ids(sessionmaker, alice.id) == {
        event["workout"]["id"] for event in read if event["type"] == "updated"
    }

    # In the same window a workout saved at Hevy reaches bob: his sync asks at high priority.
    saved = await _add_workout(fake_hevy_client, 2)
    summaries = SummaryQueue()  # a new workout, saved now: its summary is queued (P9.15)
    sync = hevy_sync(ctx(bob, "hevy-sync", queue=summaries), bob.id)
    assert await job_outcome(sync) == "synced"
    assert await _hevy_ids(sessionmaker, bob.id) == {saved}
    assert len(summaries.summaries) == 1
    assert hevy_calls(fake_hevy, EVENTS) == LOW_SHARE + 1

    # The import still waits in this window, and asks nothing.
    again = await job_outcome(hevy_backfill(ctx(alice, "hevy-backfill"), alice.id))
    assert _deferred_until(again, fake_clock) == end + MARGIN
    assert hevy_calls(fake_hevy, EVENTS) == LOW_SHARE + 1

    # The next window: the rest of the history.
    fake_clock.set(end + MARGIN)
    assert await job_outcome(hevy_backfill(ctx(alice, "hevy-backfill"), alice.id)) == "finished"
    counted = await fake_hevy_client.get("/v1/workouts/count", headers={"api-key": KEY_1})
    count = counted.json()["workout_count"]
    assert len(await _hevy_ids(sessionmaker, alice.id)) == count == SEED_WORKOUTS
    assert hevy_calls(fake_hevy, EVENTS) == PAGES + 1
    # The budget kept every job below Hevy's own limit.
    assert hevy_calls(fake_hevy, EVENTS, "429") == 0


async def test_a_429_closes_the_window_for_both_until_it_ends(
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    cipher: TokenCipher,
    hevy_settings: Settings,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    fake_clock: FakeClock,
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    links = fake_backed_client(fake_hevy_client, hevy_settings, clock=fake_clock.now)
    await _connected(sessionmaker, cipher, links, fake_hevy, alice, 1)
    await _connected(sessionmaker, cipher, links, fake_hevy, bob, 2)
    await _imported_already(sessionmaker, bob.id, fake_clock.now())
    # Our own budget never refuses here: Hevy's window runs out first.
    budget = HevyBudget(redis, hevy_settings.hevy_requests_per_5min, fake_clock.now)
    hevy = _budgeted(fake_hevy_client, hevy_settings, budget, fake_clock)

    def ctx(user: Account, job: str, **kwargs: Any) -> dict[str, Any]:
        return job_ctx(
            sessionmaker, cipher, hevy, f"{job}:{user.id}", clock=fake_clock.now, **kwargs
        )

    # Two pages of the import, then it yields.
    yielded = await job_outcome(
        hevy_backfill(ctx(alice, "hevy-backfill", backfill_pages=2), alice.id)
    )
    assert isinstance(yielded, Retry)
    assert await _cursor(sessionmaker, alice.id) == {"page": 2, "page_count": PAGES}
    saved = await _add_workout(fake_hevy_client, 2)

    # Others on the same address use up Hevy's window behind our back.
    used = fake_hevy.stats_json()["rate_limit"]["used"]
    limit = await fake_hevy_client.post("/_control/config", json={"rate_limit_per_5min": used + 3})
    assert limit.status_code == 200, limit.text
    for _ in range(3):
        other = await fake_hevy_client.get("/v1/user/info", headers={"api-key": KEY_2})
        assert other.status_code == 200, other.text

    # The import's next page meets Hevy's 429: the window closes for every priority until it ends.
    end = window_end(fake_clock.now())
    met = await job_outcome(hevy_backfill(ctx(alice, "hevy-backfill"), alice.id))
    assert _deferred_until(met, fake_clock) == end + MARGIN
    assert hevy_calls(fake_hevy, EVENTS, "429") == 1
    assert await _cursor(sessionmaker, alice.id) == {"page": 2, "page_count": PAGES}

    # bob's sync, at high priority, defers to the same moment without a request.
    requests = fake_hevy.stats_json()["total"]
    waited = await job_outcome(hevy_sync(ctx(bob, "hevy-sync"), bob.id))
    assert _deferred_until(waited, fake_clock) == end + MARGIN
    assert fake_hevy.stats_json()["total"] == requests
    assert await _hevy_ids(sessionmaker, bob.id) == set()
    # So does the import, at low priority, when it runs again inside the window.
    again = await job_outcome(hevy_backfill(ctx(alice, "hevy-backfill"), alice.id))
    assert _deferred_until(again, fake_clock) == end + MARGIN
    assert fake_hevy.stats_json()["total"] == requests

    # After the window both finish: Hevy's window has started again, and the others are gone.
    fake_clock.set(end + MARGIN)
    restored = await fake_hevy_client.post("/_control/config", json={"rate_limit_per_5min": 1000})
    assert restored.status_code == 200, restored.text
    summaries = SummaryQueue()  # a new workout, saved now: its summary is queued (P9.15)
    sync = hevy_sync(ctx(bob, "hevy-sync", queue=summaries), bob.id)
    assert await job_outcome(sync) == "synced"
    assert await _hevy_ids(sessionmaker, bob.id) == {saved}
    assert len(summaries.summaries) == 1
    assert await job_outcome(hevy_backfill(ctx(alice, "hevy-backfill"), alice.id)) == "finished"
    assert len(await _hevy_ids(sessionmaker, alice.id)) == SEED_WORKOUTS
    assert hevy_calls(fake_hevy, EVENTS, "429") == 1  # never more than the first
