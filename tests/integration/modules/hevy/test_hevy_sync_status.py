"""P9.14 spec item 8: the `hevy` block of `GET /v1/sync/status` holds the caller's import, sync,
counts of imported workouts and skipped sets, the shared request budget and the Hevy client's
breakers; null without a connection and while Hevy is off."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, create_user, signed_in
from tests.support.hevy_connections import KEY_1, KEY_2, connect_hevy
from tests.support.hevy_workouts import hevy_workout_json, store_hevy_workout
from trainsync.core.crypto import TokenCipher
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.integrations.hevy.budget import HevyBudget
from trainsync.integrations.hevy.client import HEVY_BREAKER_KEY_PREFIX
from trainsync.integrations.resilience.breaker import BreakerState
from trainsync.integrations.resilience.breaker_status import RedisBreakerPublisher
from trainsync.modules.hevy.models import HevyConnection

NOW = datetime(2026, 12, 10, 9, 17, tzinfo=UTC)
WINDOW_START = datetime(2026, 12, 10, 9, 15, tzinfo=UTC)
WINDOW_END = datetime(2026, 12, 10, 9, 20, tzinfo=UTC)
LIMIT = 10  # HEVY_REQUESTS_PER_5MIN here; the low priority stops at 8
STARTED = datetime(2026, 12, 9, 8, 0, 2, tzinfo=UTC)
FINISHED = datetime(2026, 12, 9, 8, 4, 30, tzinfo=UTC)
SYNCED = datetime(2026, 12, 10, 9, 0, 4, tzinfo=UTC)
EVENTS_SINCE = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
HEVY_RETRY_AT = NOW + timedelta(seconds=30)
STRAVA_RETRY_AT = NOW + timedelta(seconds=60)


def _z(at: datetime) -> str:
    return at.isoformat().replace("+00:00", "Z")


@pytest.fixture
def hevy_settings(integration_settings: Settings) -> Settings:
    return integration_settings.model_copy(
        update={
            "hevy_enabled": True,
            "hevy_api_base_url": "http://hevy.invalid",
            "hevy_requests_per_5min": LIMIT,
        }
    )


async def _connected(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    account: Account,
    key: str,
    **state: object,
) -> None:
    await connect_hevy(sessionmaker, cipher, account.id, hevy_user_id=f"hevy-{account.id}", key=key)
    if not state:
        return
    async with sessionmaker.begin() as session:
        await session.execute(
            update(HevyConnection).where(HevyConnection.user_id == account.id).values(**state)
        )


async def _imported(
    sessionmaker: async_sessionmaker[AsyncSession], account: Account, *skipped: dict[str, int]
) -> None:
    for n, counts in enumerate(skipped):
        raw = hevy_workout_json(f"5c1d2e3f-0000-4000-8000-{account.id:06d}{n:06d}")
        await store_hevy_workout(sessionmaker, account.id, raw, skipped=counts)


async def _breakers_and_budget(redis: Redis) -> None:
    """A Hevy breaker open in one process, a Strava breaker open in another, and four calls of
    the current window used before a 429 closed it."""
    clock = lambda: NOW  # noqa: E731
    await RedisBreakerPublisher(redis, "worker@test:2", clock, prefix=HEVY_BREAKER_KEY_PREFIX)(
        BreakerState.OPEN, HEVY_RETRY_AT
    )
    await RedisBreakerPublisher(redis, "worker@test:1", clock)(BreakerState.OPEN, STRAVA_RETRY_AT)
    budget = HevyBudget(redis, LIMIT, clock)
    for _ in range(4):
        assert (await budget.allow("high")).allowed
    await budget.close_window()


async def _status(app: FastAPI, account: Account) -> dict[str, Any]:
    async with signed_in(app, account) as api:
        response = await api.get("/v1/sync/status")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_the_block_shows_the_caller_s_import_sync_counts_budget_and_breaker(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    app.state.clock = lambda: NOW
    await _connected(
        sessionmaker,
        cipher,
        alice,
        KEY_1,
        status="invalid",
        last_error="invalid_key",
        backfill_started_at=STARTED,
        backfill_cursor={"page": 45, "page_count": 45},
        backfill_finished_at=FINISHED,
        events_since=EVENTS_SINCE,
        last_synced_at=SYNCED,
    )
    await _imported(
        sessionmaker,
        alice,
        {"not_projected_type": 2, "untracked": 1},
        {"not_projected_type": 1, "no_link": 3},
        {},
    )
    await _connected(
        sessionmaker,
        cipher,
        bob,
        KEY_2,
        backfill_started_at=STARTED,
        backfill_cursor={"page": 2, "page_count": 7},
    )
    await _imported(sessionmaker, bob, {"no_reps": 5})
    await _breakers_and_budget(redis)

    hevy_circuit = {
        "state": "open",
        "processes": [
            {
                "process": "worker@test:2",
                "state": "open",
                "retry_at": _z(HEVY_RETRY_AT),
                "changed_at": _z(NOW),
            }
        ],
    }
    budget = {"used_ratio": 0.4, "window_start": _z(WINDOW_START), "blocked_until": _z(WINDOW_END)}
    alice_status = await _status(app, alice)
    assert alice_status["hevy"] == {
        "status": "invalid",
        "last_error": "invalid_key",
        "first_import": {
            "started_at": _z(STARTED),
            "finished_at": _z(FINISHED),
            "pages_read": 45,
            "page_count": 45,
        },
        "last_synced_at": _z(SYNCED),
        "events_since": _z(EVENTS_SINCE),
        "workouts": 3,
        "skipped_sets": {"not_projected_type": 3, "untracked": 1, "no_link": 3},
        "budget": budget,
        "circuit": hevy_circuit,
    }
    # The Strava circuit reads only Strava's breakers.
    assert [p["process"] for p in alice_status["circuit"]["processes"]] == ["worker@test:1"]

    assert (await _status(app, bob))["hevy"] == {
        "status": "active",
        "last_error": None,
        "first_import": {
            "started_at": _z(STARTED),
            "finished_at": None,
            "pages_read": 2,
            "page_count": 7,
        },
        "last_synced_at": None,
        "events_since": None,
        "workouts": 1,
        "skipped_sets": {"no_reps": 5},
        "budget": budget,  # one budget for every user of the server
        "circuit": hevy_circuit,
    }


async def test_a_connection_before_its_first_page(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    app.state.clock = lambda: NOW
    await _connected(sessionmaker, cipher, alice, KEY_1)
    block = (await _status(app, alice))["hevy"]
    assert block["first_import"] == {
        "started_at": None,
        "finished_at": None,
        "pages_read": 0,
        "page_count": None,
    }
    assert (block["workouts"], block["skipped_sets"]) == (0, {})
    assert block["budget"] == {
        "used_ratio": 0.0,
        "window_start": _z(WINDOW_START),
        "blocked_until": None,
    }
    assert block["circuit"] == {"state": "closed", "processes": []}


async def test_no_block_without_a_connection(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    carol = await create_user(sessionmaker, "carol@example.com")
    await _connected(sessionmaker, cipher, alice, KEY_1)
    await _imported(sessionmaker, alice, {"untracked": 1})
    assert (await _status(app, alice))["hevy"] is not None
    assert (await _status(app, carol))["hevy"] is None


async def test_no_block_while_hevy_is_off(
    hevy_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    await _connected(sessionmaker, cipher, alice, KEY_1)
    await _imported(sessionmaker, alice, {"untracked": 1})
    app = create_app(hevy_settings.model_copy(update={"hevy_enabled": False}))
    async with LifespanManager(app):
        assert (await _status(app, alice))["hevy"] is None
