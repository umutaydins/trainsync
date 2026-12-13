"""Per-process circuit breaker for the calls of one provider (docs/diagrams.md §13, ADR 0005).

`closed` → `open` after `failure_threshold` consecutive failures; `open` → `half_open` once the
cooldown has passed; in `half_open` exactly one probe goes through, and its outcome closes or
reopens the circuit. What counts is the provider's `BreakerProfile`: only its `failure` error
(5xx / timeouts / network errors after retries are exhausted) is a failure. Any other error of
the provider, including 4xx and 429, proves the provider is up and counts as a success. Errors
that say nothing about the provider (a cancelled task, a database error while loading a token)
leave the state alone.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from prometheus_client import Gauge

from trainsync.core.clock import Clock, utc_now
from trainsync.core.logging import get_logger

log = get_logger(__name__)

DEFAULT_FAILURE_THRESHOLD = 5
DEFAULT_COOLDOWN = timedelta(seconds=30)


class BreakerState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


_GAUGE_VALUE = {"closed": 0, "half_open": 1, "open": 2}

# Called after every state change with the new state and, when open, the time a probe is allowed.
BreakerListener = Callable[[BreakerState, datetime | None], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class BreakerProfile:
    """What one provider's breaker counts, raises and reports."""

    # Counts toward opening: the provider did not answer, retries are exhausted.
    failure: type[Exception]
    # The provider's base error: any other error of it means the provider answered.
    answered: type[Exception]
    # Raised while the circuit is open, built with the time a probe is allowed.
    open_error: type[Exception]
    # Set to 0 closed, 1 half_open, 2 open on every change; `None`: state in Redis only.
    gauge: Gauge | None = None
    # Added as the field `breaker` to every log line of this breaker when set.
    label: str | None = None


class CircuitBreaker:
    def __init__(
        self,
        failure_threshold: int = DEFAULT_FAILURE_THRESHOLD,
        cooldown: timedelta = DEFAULT_COOLDOWN,
        clock: Clock = utc_now,
        listener: BreakerListener | None = None,
        *,
        profile: BreakerProfile,
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be at least 1")
        self.failure_threshold = failure_threshold
        self.cooldown = cooldown
        self._clock = clock
        self._profile = profile
        # Passed with every log call, not bound once: a bound logger keeps the logging set-up
        # of the moment it was bound.
        self._fields: dict[str, str] = {"breaker": profile.label} if profile.label else {}
        self._state = BreakerState.CLOSED
        self._failures = 0
        self._opened_at: datetime | None = None
        self._probe = asyncio.Lock()
        self._listener = listener
        self._changed = False

    @property
    def state(self) -> BreakerState:
        """`open` reads as `half_open` once the cooldown has passed (the next call probes)."""
        if self._state is BreakerState.OPEN and self._clock() >= self._retry_at():
            return BreakerState.HALF_OPEN
        return self._state

    @asynccontextmanager
    async def guard(self) -> AsyncIterator[None]:
        """Wrap one logical call; raises the profile's `open_error` without running it if not
        allowed."""
        profile = self._profile
        try:
            probe = await self.before_call()
        finally:
            await self._notify()
        try:
            yield
        except profile.failure:
            self.on_failure(probe=probe)
            raise
        except profile.open_error:
            raise
        except profile.answered:
            self.on_success(probe=probe)
            raise
        else:
            self.on_success(probe=probe)
        finally:
            if probe:
                self._probe.release()
            await self._notify()

    async def before_call(self) -> bool:
        """Admit a call or raise the profile's `open_error`. Returns `True` for the half-open
        probe, which holds the probe lock until `guard` releases it."""
        state = self.state
        if state is BreakerState.CLOSED:
            return False
        if state is BreakerState.OPEN:
            raise self._profile.open_error(self._retry_at())
        if self._probe.locked():
            # Another call is probing; ask again after one more cooldown.
            raise self._profile.open_error(self._clock() + self.cooldown)
        await self._probe.acquire()  # uncontended: returns without yielding
        if self._state is not BreakerState.HALF_OPEN:
            self._set(BreakerState.HALF_OPEN)
            log.info("circuit_half_open", **self._fields)
        return True

    def on_success(self, *, probe: bool) -> None:
        if probe:
            self._close()
        elif self._state is BreakerState.CLOSED:
            self._failures = 0
        # A call admitted before the circuit opened says nothing about the provider now.

    def on_failure(self, *, probe: bool) -> None:
        if probe:
            self._open()
        elif self._state is BreakerState.CLOSED:
            self._failures += 1
            if self._failures >= self.failure_threshold:
                self._open()

    def _open(self) -> None:
        self._opened_at = self._clock()
        self._set(BreakerState.OPEN)
        log.warning(
            "circuit_opened", failures=self._failures, retry_at=self._retry_at(), **self._fields
        )

    def _close(self) -> None:
        self._failures = 0
        self._opened_at = None
        self._set(BreakerState.CLOSED)
        log.info("circuit_closed", **self._fields)

    def _set(self, state: BreakerState) -> None:
        self._state = state
        self._changed = True
        if self._profile.gauge is not None:
            self._profile.gauge.set(_GAUGE_VALUE[state.value])

    async def _notify(self) -> None:
        if not self._changed or self._listener is None:
            return
        self._changed = False
        retry_at = self._retry_at() if self._state is BreakerState.OPEN else None
        try:
            await self._listener(self._state, retry_at)
        except Exception:
            # Publishing the state is best effort; it must never break a call.
            log.warning("circuit_listener_failed", exc_info=True, **self._fields)

    def _retry_at(self) -> datetime:
        if self._opened_at is None:
            raise RuntimeError("circuit has no open time")
        return self._opened_at + self.cooldown
