"""Per-process circuit breaker for Strava calls (docs/diagrams.md §13, ADR 0005).

The class is the shared one (`integrations/resilience/breaker.py`); this is its Strava profile.
Only `StravaUnavailable` (5xx / timeouts / network errors after retries are exhausted) is a
failure. Any other answer from Strava, including 4xx and 429, proves Strava is up and counts as a
success. While open it raises `CircuitOpen` and `strava_circuit_state` follows every change.
"""

from datetime import timedelta

from trainsync.core.clock import Clock, utc_now
from trainsync.core.metrics import STRAVA_CIRCUIT_STATE
from trainsync.integrations.resilience import breaker as shared
from trainsync.integrations.resilience.breaker import (
    DEFAULT_COOLDOWN,
    DEFAULT_FAILURE_THRESHOLD,
    BreakerListener,
    BreakerProfile,
    BreakerState,
)
from trainsync.integrations.strava.errors import CircuitOpen, StravaError, StravaUnavailable

__all__ = [
    "DEFAULT_COOLDOWN",
    "DEFAULT_FAILURE_THRESHOLD",
    "STRAVA_BREAKER",
    "BreakerListener",
    "BreakerState",
    "CircuitBreaker",
]

STRAVA_BREAKER = BreakerProfile(
    failure=StravaUnavailable,
    answered=StravaError,
    open_error=CircuitOpen,
    gauge=STRAVA_CIRCUIT_STATE,
)


class CircuitBreaker(shared.CircuitBreaker):
    """The breaker of one process's `StravaClient`."""

    def __init__(
        self,
        failure_threshold: int = DEFAULT_FAILURE_THRESHOLD,
        cooldown: timedelta = DEFAULT_COOLDOWN,
        clock: Clock = utc_now,
        listener: BreakerListener | None = None,
    ) -> None:
        super().__init__(failure_threshold, cooldown, clock, listener, profile=STRAVA_BREAKER)
