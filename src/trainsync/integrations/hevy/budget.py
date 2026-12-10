"""Hevy's request budget: may a call of a given priority go to Hevy now? (ADR 0040, ADR 0004)

Hevy allows 1,000 requests per 5 minutes per IP address, so every user of this deployment shares
one budget. It is counted in Redis per 5-minute clock window, up to `HEVY_REQUESTS_PER_5MIN`
(default 600). Hevy's window starts with its first request and ours with the clock; the margin
below 1,000 absorbs that, and the few calls that processes counting at the same moment let through.
`low` (first import, routine push, body measurements, templates) stops at 80 % and waits for the
next window; `high` (webhook fetches, incremental syncs) goes on until the budget is used up. A 429
from Hevy closes the window for both until it ends (docs/diagrams.md §16 for Strava's version).
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol

from redis.asyncio import Redis

from trainsync.core.clock import Clock, utc_now
from trainsync.core.metrics import HEVY_BUDGET_USED

# `high`: webhook-driven fetches and incremental syncs. `low`: everything that can wait.
Priority = Literal["high", "low"]

WINDOW = timedelta(minutes=5)
LOW_PRIORITY_SHARE = 0.8
USED_KEY_PREFIX = "hevy:budget:used:"
CLOSED_KEY = "hevy:budget:closed_until"


@dataclass(frozen=True, slots=True)
class Allowance:
    allowed: bool
    resume_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class BudgetUsage:
    """The current window as every process counted it, for the status endpoint."""

    used: int
    limit: int
    window_start: datetime
    closed_until: datetime | None  # set after a 429, until the window ends

    @property
    def used_ratio(self) -> float:
        return self.used / self.limit


class BudgetHook(Protocol):
    """What the Hevy client needs from its budget (implemented by `HevyBudget`)."""

    async def allow(self, priority: Priority) -> Allowance: ...

    async def close_window(self) -> datetime:
        """After a 429: refuse every call until the current window ends, which is returned."""
        ...


def window_start(now: datetime) -> datetime:
    """The 5-minute clock window `now` falls in: 12:00, 12:05, 12:10, ... (UTC)."""
    seconds = int(now.timestamp())
    return datetime.fromtimestamp(seconds - seconds % int(WINDOW.total_seconds()), UTC)


def window_end(now: datetime) -> datetime:
    return window_start(now) + WINDOW


def decide(
    used: int, limit: int, closed_until: datetime | None, priority: Priority, now: datetime
) -> Allowance:
    """Pure budget decision: `used` calls were counted in the window of `now`."""
    if closed_until is not None and closed_until > now:
        return Allowance(False, closed_until)
    ceiling = limit if priority == "high" else limit * LOW_PRIORITY_SHARE
    if used >= ceiling:
        return Allowance(False, window_end(now))
    return Allowance(True)


class HevyBudget:
    """The budget shared through Redis by the API and every worker."""

    def __init__(self, redis: Redis, limit: int, clock: Clock = utc_now) -> None:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        self._redis = redis
        self._limit = limit
        self._clock = clock

    async def allow(self, priority: Priority) -> Allowance:
        """Decide, and count the call when it may go. Reading and counting are two round trips,
        as for Strava (ADR 0004): processes deciding at the same moment can overshoot a little."""
        now = self._clock()
        key = f"{USED_KEY_PREFIX}{window_start(now).isoformat()}"
        async with self._redis.pipeline(transaction=False) as pipe:
            pipe.get(key)
            pipe.get(CLOSED_KEY)
            used_raw, closed_raw = await pipe.execute()
        used = int(used_raw or 0)
        closed_until = datetime.fromisoformat(_text(closed_raw)) if closed_raw else None
        allowance = decide(used, self._limit, closed_until, priority, now)
        if allowance.allowed:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, _ttl_seconds(window_end(now) - now))
                used, _ = await pipe.execute()
        HEVY_BUDGET_USED.set(used / self._limit)
        return allowance

    async def close_window(self) -> datetime:
        now = self._clock()
        retry_at = window_end(now)
        await self._redis.set(CLOSED_KEY, retry_at.isoformat(), ex=_ttl_seconds(retry_at - now))
        return retry_at

    async def usage(self) -> BudgetUsage:
        """Read the current window without counting a call (P9.14, `GET /v1/sync/status`)."""
        now = self._clock()
        start = window_start(now)
        async with self._redis.pipeline(transaction=False) as pipe:
            pipe.get(f"{USED_KEY_PREFIX}{start.isoformat()}")
            pipe.get(CLOSED_KEY)
            used_raw, closed_raw = await pipe.execute()
        closed_until = datetime.fromisoformat(_text(closed_raw)) if closed_raw else None
        return BudgetUsage(
            used=int(used_raw or 0),
            limit=self._limit,
            window_start=start,
            closed_until=closed_until if closed_until is not None and closed_until > now else None,
        )


def _text(value: bytes | str) -> str:
    return value.decode() if isinstance(value, bytes) else value


def _ttl_seconds(delta: timedelta) -> int:
    # Only for cleanup: decisions compare stored timestamps with the injected clock.
    return max(60, int(delta.total_seconds()) + 60)
