"""P9.11, acceptance 3: above 80 % of the budget a low-priority call waits and a high-priority call
goes through (the pure decision, and the client in front of it). The Redis-backed budget is in
tests/integration/integrations/hevy/test_hevy_redis.py."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta, timezone

import httpx
import pytest
import respx

from tests.support.hevy import (
    API,
    KEY,
    NOW,
    WORKOUT_ID,
    ManualClock,
    MemoryBudget,
    make_client,
    workout_json,
)
from trainsync.core.settings import Settings
from trainsync.integrations.hevy.budget import (
    Allowance,
    Priority,
    decide,
    window_end,
    window_start,
)
from trainsync.integrations.hevy.errors import HevyRateLimited

LIMIT = 600
WINDOW_END = datetime(2026, 10, 17, 12, 10, tzinfo=UTC)  # NOW is 12:07


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


@pytest.mark.parametrize(
    ("used", "priority", "closed_until", "expected"),
    [
        (479, "low", None, Allowance(True)),
        (480, "low", None, Allowance(False, WINDOW_END)),
        (480, "high", None, Allowance(True)),
        (599, "high", None, Allowance(True)),
        (600, "high", None, Allowance(False, WINDOW_END)),
        (0, "low", WINDOW_END, Allowance(False, WINDOW_END)),
        (0, "high", WINDOW_END, Allowance(False, WINDOW_END)),
        (0, "high", NOW, Allowance(True)),  # closed until now: open again
        (0, "low", NOW - timedelta(minutes=5), Allowance(True)),
    ],
    ids=[
        "low-479",
        "low-480",
        "high-480",
        "high-599",
        "high-600",
        "low-closed",
        "high-closed",
        "closed-until-now",
        "closed-in-the-past",
    ],
)
def test_decide(
    used: int, priority: Priority, closed_until: datetime | None, expected: Allowance
) -> None:
    assert decide(used, LIMIT, closed_until, priority, NOW) == expected


def test_window_is_the_five_minute_clock_window() -> None:
    assert window_start(NOW) == datetime(2026, 10, 17, 12, 5, tzinfo=UTC)
    assert window_end(NOW) == WINDOW_END
    edge = datetime(2026, 10, 17, 12, 10, tzinfo=UTC)
    assert window_start(edge) == edge
    assert window_start(edge - timedelta(microseconds=1)) == datetime(
        2026, 10, 17, 12, 5, tzinfo=UTC
    )
    # Any time zone: the window is the UTC one.
    assert window_start(NOW.astimezone(timezone(timedelta(hours=3)))) == window_start(NOW)


async def test_memory_budget_counts_only_allowed_calls_and_starts_over_each_window() -> None:
    clock = ManualClock()
    budget = MemoryBudget(clock, limit=10)
    results = [(await budget.allow("low")).allowed for _ in range(10)]
    assert results == [True] * 8 + [False] * 2
    assert budget.used[window_start(NOW)] == 8
    clock.now = WINDOW_END
    assert (await budget.allow("low")).allowed


@respx.mock
async def test_low_priority_call_waits_above_80_percent_without_reaching_hevy(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    route = respx.get(f"{API}/v1/workouts/{WORKOUT_ID}").mock(
        return_value=httpx.Response(200, json=workout_json())
    )
    clock = ManualClock()
    budget = MemoryBudget(clock, limit=LIMIT)
    budget.used[window_start(NOW)] = 480
    with pytest.raises(HevyRateLimited) as exc_info:
        await make_client(http, settings, budget=budget, clock=clock).workout(
            KEY, WORKOUT_ID, priority="low"
        )
    assert exc_info.value.retry_at == WINDOW_END
    assert route.call_count == 0
    assert budget.used[window_start(NOW)] == 480


@respx.mock
async def test_high_priority_call_goes_through_above_80_percent(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    route = respx.get(f"{API}/v1/workouts/{WORKOUT_ID}").mock(
        return_value=httpx.Response(200, json=workout_json())
    )
    clock = ManualClock()
    budget = MemoryBudget(clock, limit=LIMIT)
    budget.used[window_start(NOW)] = 480
    client = make_client(http, settings, budget=budget, clock=clock)
    assert (await client.workout(KEY, WORKOUT_ID, priority="high")).id == WORKOUT_ID
    assert route.call_count == 1
    assert budget.used[window_start(NOW)] == 481
