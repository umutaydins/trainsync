"""Typed errors raised by the Hevy client.

No error text holds a response body or the API key: the text of an exception can be logged
(docs/conventions/design-rules.md, "Logs"). Hevy's own `error` text of a refused request is an
attribute of `HevyBadRequest`, never part of its message. Names follow the Strava client's, hence
the N818 exemptions.
"""

from datetime import datetime


class HevyError(Exception):
    """Base class for every error the Hevy client raises."""


class HevyUnauthorized(HevyError):  # noqa: N818
    """Hevy refused the API key (401): wrong, revoked, or the account lost Hevy Pro."""


class HevyNotFound(HevyError):  # noqa: N818
    """The requested object does not exist for this key (404)."""


class HevyBadRequest(HevyError):  # noqa: N818
    """Hevy refused the request with another 4xx (400, 403, 409, ...)."""

    def __init__(self, status_code: int, error: str | None = None) -> None:
        super().__init__(f"hevy rejected the request with {status_code}")
        self.status_code = status_code
        # Hevy's `error` field, such as `routine-limit-exceeded`; never in the message.
        self.error = error


class HevyRateLimited(HevyError):  # noqa: N818
    """Hevy answered 429 or the shared budget denied the call; retry after `retry_at`."""

    def __init__(self, retry_at: datetime) -> None:
        super().__init__(f"hevy rate limited until {retry_at.isoformat()}")
        self.retry_at = retry_at


class HevyUnavailable(HevyError):  # noqa: N818
    """No answer: network errors, timeouts or 5xx after the retries (none for a sent create)."""


class HevyCircuitOpen(HevyError):  # noqa: N818
    """The Hevy circuit breaker is open; no call was made. Retry after `retry_at`."""

    def __init__(self, retry_at: datetime) -> None:
        super().__init__(f"hevy circuit open until {retry_at.isoformat()}")
        self.retry_at = retry_at


class HevyBadResponse(HevyError):  # noqa: N818
    """Hevy answered, but the body is not what its documentation describes."""
