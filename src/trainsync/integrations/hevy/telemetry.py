"""Per-attempt metrics and the `hevy_call` log line (endpoint template, status, duration, attempt,
error type). Never the key, the URL's values or a body."""

import time
from http import HTTPStatus

from trainsync.core.logging import get_logger
from trainsync.core.metrics import HEVY_REQUEST_DURATION, HEVY_REQUESTS

log = get_logger("trainsync.integrations.hevy.client")

MS_PER_SECOND = 1000


def log_call(
    endpoint: str,
    status: int | None,
    started: float,
    attempt: int,
    *,
    error: str | None = None,
) -> None:
    """`endpoint` is the method and path template, such as `GET /v1/workouts/{workoutId}`."""
    duration = time.perf_counter() - started
    HEVY_REQUESTS.labels(endpoint, "error" if status is None else str(status)).inc()
    HEVY_REQUEST_DURATION.labels(endpoint).observe(duration)
    emit = log.warning if _went_wrong(status) else log.info
    emit(
        "hevy_call",
        endpoint=endpoint,
        status=status,
        duration_ms=round(duration * MS_PER_SECOND, 1),
        attempt=attempt + 1,
        error=error,
    )


def _went_wrong(status: int | None) -> bool:
    """No answer, a refused key, the rate limit or a server error: worth a warning."""
    return (
        status is None
        or status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.TOO_MANY_REQUESTS)
        or status >= HTTPStatus.INTERNAL_SERVER_ERROR
    )
