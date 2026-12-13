"""The Hevy budget and breaker state in a real Redis (ADR 0040): one 5-minute window shared by
every process, two priorities, a 429 that closes the window, the read of the window for the
status (P9.14), and the breaker's state under its own key prefix so the Strava status never reads
it."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from prometheus_client import REGISTRY
from redis.asyncio import Redis

from tests.support.hevy import API, KEY, ManualClock, Recorder
from trainsync.core.settings import Settings
from trainsync.integrations.hevy.budget import HevyBudget, window_start
from trainsync.integrations.hevy.client import HEVY_BREAKER_KEY_PREFIX, build_hevy_client
from trainsync.integrations.hevy.errors import HevyUnavailable
from trainsync.integrations.resilience.breaker import BreakerState
from trainsync.integrations.strava.breaker import CircuitBreaker as StravaBreaker
from trainsync.integrations.strava.breaker_status import RedisBreakerPublisher as StravaPublisher
from trainsync.integrations.strava.breaker_status import read_breakers
from trainsync.integrations.strava.errors import StravaUnavailable

NOW = datetime(2026, 10, 17, 12, 7, tzinfo=UTC)
WINDOW_END = datetime(2026, 10, 17, 12, 10, tzinfo=UTC)


def used_key(at: datetime) -> str:
    return f"hevy:budget:used:{window_start(at).isoformat()}"


async def test_budget_counts_allowed_calls_per_window_in_redis(redis: Redis) -> None:
    clock = ManualClock(NOW)
    budget = HevyBudget(redis, 600, clock)
    for _ in range(3):
        assert (await budget.allow("low")).allowed
    assert int(await redis.get(used_key(NOW))) == 3
    assert 0 < await redis.ttl(used_key(NOW)) <= 3 * 60 + 60

    clock.now = WINDOW_END  # the next window counts from zero
    assert (await budget.allow("low")).allowed
    assert int(await redis.get(used_key(WINDOW_END))) == 1
    assert int(await redis.get(used_key(NOW))) == 3


async def test_low_waits_above_80_percent_and_high_goes_on(redis: Redis) -> None:
    budget = HevyBudget(redis, 10, ManualClock(NOW))
    await redis.set(used_key(NOW), 8)
    low = await budget.allow("low")
    assert (low.allowed, low.resume_at) == (False, WINDOW_END)
    assert int(await redis.get(used_key(NOW))) == 8  # a refused call is not counted
    assert (await budget.allow("high")).allowed
    assert (await budget.allow("high")).allowed
    high = await budget.allow("high")
    assert (high.allowed, high.resume_at) == (False, WINDOW_END)
    assert int(await redis.get(used_key(NOW))) == 10


async def test_closed_window_refuses_both_until_it_ends(redis: Redis) -> None:
    clock = ManualClock(NOW)
    budget = HevyBudget(redis, 600, clock)
    assert await budget.close_window() == WINDOW_END
    for priority in ("low", "high"):
        allowance = await budget.allow(priority)  # type: ignore[arg-type]
        assert (allowance.allowed, allowance.resume_at) == (False, WINDOW_END)
    clock.now = WINDOW_END
    assert (await budget.allow("low")).allowed


async def test_two_processes_share_one_window(redis: Redis) -> None:
    clock = ManualClock(NOW)
    api, worker = HevyBudget(redis, 10, clock), HevyBudget(redis, 10, clock)
    for _ in range(4):
        assert (await api.allow("low")).allowed
        assert (await worker.allow("low")).allowed
    assert not (await api.allow("low")).allowed
    assert not (await worker.allow("low")).allowed
    await api.close_window()
    assert not (await worker.allow("high")).allowed


async def test_usage_reads_without_counting(redis: Redis) -> None:
    """P9.14: `GET /v1/sync/status` reads the shared window; reading it counts no call."""
    clock = ManualClock(NOW)
    budget = HevyBudget(redis, 600, clock)
    for _ in range(3):
        assert (await budget.allow("low")).allowed
    open_window = await budget.usage()
    assert (open_window.used, open_window.closed_until) == (3, None)
    assert int(await redis.get(used_key(NOW))) == 3  # the read counted no call
    await budget.close_window()
    first = await budget.usage()
    assert (first.used, first.limit, first.window_start, first.closed_until) == (
        3,
        600,
        window_start(NOW),
        WINDOW_END,
    )
    assert first.used_ratio == 3 / 600
    assert await budget.usage() == first
    assert int(await redis.get(used_key(NOW))) == 3

    # The next window: nothing used yet, and the closed window lies behind (its key may outlive
    # it in Redis).
    clock.now = WINDOW_END
    later = await budget.usage()
    assert (later.used, later.window_start, later.closed_until) == (0, WINDOW_END, None)


async def test_budget_used_gauge_follows_the_window(redis: Redis) -> None:
    clock = ManualClock(NOW)
    budget = HevyBudget(redis, 10, clock)
    for _ in range(4):
        await budget.allow("high")
    assert REGISTRY.get_sample_value("hevy_budget_used") == 0.4
    clock.now = WINDOW_END + timedelta(seconds=1)
    await budget.allow("high")
    assert REGISTRY.get_sample_value("hevy_budget_used") == 0.1


@respx.mock
async def test_hevy_breaker_state_is_published_under_its_own_prefix(
    redis: Redis, settings: Settings
) -> None:
    clock = ManualClock(NOW)
    strava = StravaBreaker(1, timedelta(seconds=30), clock, StravaPublisher(redis, "w@1", clock))
    with pytest.raises(StravaUnavailable):
        async with strava.guard():
            raise StravaUnavailable("503")

    respx.get(f"{API}/v1/user/info").mock(return_value=httpx.Response(503))
    hevy_settings = settings.model_copy(
        update={"hevy_api_base_url": API, "hevy_breaker_failure_threshold": 1}
    )
    async with httpx.AsyncClient() as http:
        client = build_hevy_client(
            http, hevy_settings, redis, "w@2", clock=clock, sleep=Recorder().sleep
        )
        with pytest.raises(HevyUnavailable):
            await client.user_info(KEY)
    assert client.breaker_state is BreakerState.OPEN

    # The Strava status and the stack alert read the default prefix: Strava's key only.
    assert [r.process for r in await read_breakers(redis)] == ["w@1"]
    (hevy,) = await read_breakers(redis, HEVY_BREAKER_KEY_PREFIX)
    assert (hevy.process, hevy.state) == ("w@2", BreakerState.OPEN)
    assert hevy.retry_at == NOW + timedelta(seconds=settings.hevy_breaker_cooldown_s)
    assert int(await redis.get(used_key(NOW))) == 1  # the call went through the shared budget
