"""The only module that talks to Hevy (ADR 0040).

Every call takes the user's API key as a `SecretStr` and keeps nothing of it: the key goes into
the `api-key` header of one request and nowhere else (no URL, log field, error text or attribute).
A call passes the shared budget first, then this process's circuit breaker, then `_send`:
explicit timeouts on the process's shared `httpx.AsyncClient`, retries with full jitter on
network errors, timeouts and 5xx (a create only when it was never sent: Hevy has no delete), and
429 → the window is closed for everyone and `HevyRateLimited` is raised without a retry.
"""

import json
import random
import time
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import TypeVar
from urllib.parse import quote

import httpx
from pydantic import BaseModel, SecretStr, ValidationError
from redis.asyncio import Redis

from trainsync.core.clock import Clock, Sleep, real_sleep, utc_now
from trainsync.core.metrics import HEVY_RETRIES
from trainsync.core.settings import Settings
from trainsync.integrations.hevy.budget import BudgetHook, HevyBudget, Priority, window_end
from trainsync.integrations.hevy.errors import (
    HevyBadRequest,
    HevyBadResponse,
    HevyCircuitOpen,
    HevyError,
    HevyNotFound,
    HevyRateLimited,
    HevyUnauthorized,
    HevyUnavailable,
)
from trainsync.integrations.hevy.models import (
    BodyMeasurementsPage,
    ExerciseTemplatesPage,
    NewExerciseTemplate,
    Routine,
    RoutineDraft,
    RoutineFolder,
    RoutineFoldersPage,
    RoutineResponse,
    RoutinesPage,
    UserInfo,
    UserInfoResponse,
    Workout,
    WorkoutCount,
    WorkoutEventsPage,
)
from trainsync.integrations.hevy.telemetry import log_call
from trainsync.integrations.resilience.breaker import (
    BreakerListener,
    BreakerProfile,
    BreakerState,
    CircuitBreaker,
)
from trainsync.integrations.resilience.breaker_status import RedisBreakerPublisher
from trainsync.integrations.resilience.retry import RetryPolicy, is_retryable

__all__ = [
    "HEVY_BREAKER",
    "HEVY_BREAKER_KEY_PREFIX",
    "HevyClient",
    "build_hevy_client",
    "describe_validation_error",
]

# The Hevy instance of the shared breaker: no gauge, its state is in Redis under its own prefix,
# so the Strava status and the stack alert never read it (ADR 0040).
HEVY_BREAKER = BreakerProfile(
    failure=HevyUnavailable,
    answered=HevyError,
    open_error=HevyCircuitOpen,
    gauge=None,
    label="hevy",
)
HEVY_BREAKER_KEY_PREFIX = "hevy:breaker:"

TIMEOUT = httpx.Timeout(connect=3.0, read=10.0, write=10.0, pool=5.0)
PAGE_SIZE = 10  # Hevy's maximum for workouts, events, routines, folders and measurements
TEMPLATE_PAGE_SIZE = 100  # Hevy's maximum for exercise templates
# A create is retried only on these: the request never left this process.
_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
_SHOWN_ERRORS = 3
_MAX_ID_LENGTH = 64

Params = Mapping[str, str | int]
Body = Mapping[str, object]
M = TypeVar("M", bound=BaseModel)


class HevyClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        settings: Settings,
        budget: BudgetHook,
        *,
        policy: RetryPolicy | None = None,
        clock: Clock = utc_now,
        sleep: Sleep = real_sleep,
        rng: random.Random | None = None,
        breaker: CircuitBreaker | None = None,
        breaker_listener: BreakerListener | None = None,
    ) -> None:
        self._http = http
        self._base_url = settings.hevy_api_base_url.rstrip("/")
        self._budget = budget
        self._policy = policy or RetryPolicy()
        self._clock = clock
        self._sleep = sleep
        self._rng = rng or random.Random()  # noqa: S311  (jitter, not crypto)
        self._breaker = breaker or CircuitBreaker(
            settings.hevy_breaker_failure_threshold,
            timedelta(seconds=settings.hevy_breaker_cooldown_s),
            clock,
            breaker_listener,
            profile=HEVY_BREAKER,
        )

    @property
    def breaker_state(self) -> BreakerState:
        return self._breaker.state

    # ------------------------------------------------------------------ reads

    async def user_info(self, key: SecretStr, *, priority: Priority = "low") -> UserInfo:
        answer = await self._fetch(UserInfoResponse, key, "GET", "/v1/user/info", priority=priority)
        return answer.data

    async def workout_events(
        self, key: SecretStr, since: datetime, page: int = 1, *, priority: Priority = "low"
    ) -> WorkoutEventsPage:
        """Events (`updated` with the workout, `deleted` with its id) since `since`, newest
        first. `since` goes to Hevy in UTC, to the second."""
        params: Params = {"page": page, "pageSize": PAGE_SIZE, "since": _timestamp(since)}
        return await self._fetch(
            WorkoutEventsPage, key, "GET", "/v1/workouts/events", params=params, priority=priority
        )

    async def workout(
        self, key: SecretStr, workout_id: str, *, priority: Priority = "low"
    ) -> Workout:
        return await self._fetch(
            Workout,
            key,
            "GET",
            "/v1/workouts/{workoutId}",
            path=f"/v1/workouts/{_segment(workout_id)}",
            priority=priority,
        )

    async def workout_count(self, key: SecretStr, *, priority: Priority = "low") -> int:
        answer = await self._fetch(
            WorkoutCount, key, "GET", "/v1/workouts/count", priority=priority
        )
        return answer.workout_count

    async def exercise_templates(
        self, key: SecretStr, page: int = 1, *, priority: Priority = "low"
    ) -> ExerciseTemplatesPage:
        params = {"page": page, "pageSize": TEMPLATE_PAGE_SIZE}
        return await self._fetch(
            ExerciseTemplatesPage,
            key,
            "GET",
            "/v1/exercise_templates",
            params=params,
            priority=priority,
        )

    async def routines(
        self, key: SecretStr, page: int = 1, *, priority: Priority = "low"
    ) -> RoutinesPage:
        params = {"page": page, "pageSize": PAGE_SIZE}
        return await self._fetch(
            RoutinesPage, key, "GET", "/v1/routines", params=params, priority=priority
        )

    async def routine_folders(
        self, key: SecretStr, page: int = 1, *, priority: Priority = "low"
    ) -> RoutineFoldersPage:
        params = {"page": page, "pageSize": PAGE_SIZE}
        return await self._fetch(
            RoutineFoldersPage, key, "GET", "/v1/routine_folders", params=params, priority=priority
        )

    async def body_measurements(
        self, key: SecretStr, page: int = 1, *, priority: Priority = "low"
    ) -> BodyMeasurementsPage:
        params = {"page": page, "pageSize": PAGE_SIZE}
        return await self._fetch(
            BodyMeasurementsPage,
            key,
            "GET",
            "/v1/body_measurements",
            params=params,
            priority=priority,
        )

    # ----------------------------------------------------------------- writes

    async def create_exercise_template(
        self, key: SecretStr, template: NewExerciseTemplate, *, priority: Priority = "low"
    ) -> str:
        """A custom exercise; returns its template id."""
        endpoint = "POST /v1/exercise_templates"
        body = {"exercise": template.model_dump(mode="json")}
        response = await self._call(
            key,
            "POST",
            endpoint,
            "/v1/exercise_templates",
            params=None,
            body=body,
            priority=priority,
        )
        return _template_id(endpoint, response.content)

    async def create_routine(
        self, key: SecretStr, routine: RoutineDraft, *, priority: Priority = "low"
    ) -> Routine:
        body = {"routine": routine.model_dump(mode="json", exclude_none=True)}
        answer = await self._fetch(
            RoutineResponse, key, "POST", "/v1/routines", body=body, priority=priority
        )
        return answer.routine

    async def update_routine(
        self,
        key: SecretStr,
        routine_id: str,
        routine: RoutineDraft,
        *,
        priority: Priority = "low",
    ) -> Routine:
        """Replace the routine `routine_id` with `routine`."""
        body = {"routine": routine.model_dump(mode="json", exclude_none=True)}
        answer = await self._fetch(
            RoutineResponse,
            key,
            "PUT",
            "/v1/routines/{routineId}",
            path=f"/v1/routines/{_segment(routine_id)}",
            body=body,
            priority=priority,
        )
        return answer.routine

    async def create_routine_folder(
        self, key: SecretStr, title: str, *, priority: Priority = "low"
    ) -> RoutineFolder:
        body = {"routine_folder": {"title": title}}
        return await self._fetch(
            RoutineFolder, key, "POST", "/v1/routine_folders", body=body, priority=priority
        )

    # --------------------------------------------------------------- plumbing

    async def _fetch(
        self,
        model: type[M],
        key: SecretStr,
        method: str,
        template: str,
        *,
        path: str | None = None,
        params: Params | None = None,
        body: Body | None = None,
        priority: Priority,
    ) -> M:
        endpoint = f"{method} {template}"
        response = await self._call(
            key, method, endpoint, path or template, params=params, body=body, priority=priority
        )
        # Parsed after the breaker has seen the answer: an unreadable body is still an answer.
        try:
            return model.model_validate_json(response.content)
        except ValidationError as exc:
            raise HevyBadResponse(f"{endpoint}: {describe_validation_error(exc)}") from None

    async def _call(
        self,
        key: SecretStr,
        method: str,
        endpoint: str,
        path: str,
        *,
        params: Params | None,
        body: Body | None,
        priority: Priority,
    ) -> httpx.Response:
        allowance = await self._budget.allow(priority)
        if not allowance.allowed:
            raise HevyRateLimited(allowance.resume_at or window_end(self._clock()))
        # After the budget check, so a budget denial is never mistaken for an answer from Hevy.
        async with self._breaker.guard():
            return await self._send(key, method, endpoint, path, params=params, body=body)
        raise AssertionError("unreachable")  # pragma: no cover

    async def _send(
        self,
        key: SecretStr,
        method: str,
        endpoint: str,
        path: str,
        *,
        params: Params | None,
        body: Body | None,
    ) -> httpx.Response:
        # The httpx frames below hold the request headers, so their errors are never chained
        # (`from None`): a rendered traceback or a logged error cannot show the key.
        create = method == "POST"
        last_attempt = self._policy.max_attempts - 1
        for attempt in range(self._policy.max_attempts):
            started = time.perf_counter()
            try:
                response = await self._http.request(
                    method,
                    f"{self._base_url}{path}",
                    params=params,
                    json=body,
                    headers={"api-key": key.get_secret_value()},
                    timeout=TIMEOUT,
                )
            except httpx.TransportError as exc:
                error = type(exc).__name__
                log_call(endpoint, None, started, attempt, error=error)
                if attempt == last_attempt or (create and not isinstance(exc, _NOT_SENT)):
                    raise HevyUnavailable(f"{endpoint}: {error}") from None
                await self._back_off(attempt)
                continue
            except httpx.RequestError as exc:
                # Not the network: an undecodable body, a redirect loop. Hevy did answer.
                error = type(exc).__name__
                log_call(endpoint, None, started, attempt, error=error)
                raise HevyBadResponse(f"{endpoint}: {error}") from None

            log_call(endpoint, response.status_code, started, attempt)
            if response.is_success:
                return response
            if response.status_code == HTTPStatus.TOO_MANY_REQUESTS:
                # Handled before `is_retryable`, which counts a 429 as retryable.
                raise HevyRateLimited(await self._budget.close_window())
            if is_retryable(response):
                if attempt == last_attempt or create:
                    raise HevyUnavailable(f"{endpoint}: {response.status_code}")
                await self._back_off(attempt)
                continue
            raise _refused(endpoint, response)
        raise AssertionError("unreachable")  # pragma: no cover

    async def _back_off(self, attempt: int) -> None:
        HEVY_RETRIES.inc()
        await self._sleep(self._policy.backoff(attempt, self._rng))


def build_hevy_client(
    http: httpx.AsyncClient,
    settings: Settings,
    redis: Redis,
    process: str,
    *,
    clock: Clock = utc_now,
    sleep: Sleep = real_sleep,
) -> HevyClient:
    """A ready client for one process: the shared budget in Redis, and this process's breaker
    publishing its state under `hevy:breaker:{process}` (`process_name(role)`)."""
    return HevyClient(
        http,
        settings,
        HevyBudget(redis, settings.hevy_requests_per_5min, clock),
        clock=clock,
        sleep=sleep,
        breaker_listener=RedisBreakerPublisher(
            redis, process, clock, prefix=HEVY_BREAKER_KEY_PREFIX
        ),
    )


def _refused(endpoint: str, response: httpx.Response) -> HevyError:
    status = response.status_code
    if status == HTTPStatus.UNAUTHORIZED:
        return HevyUnauthorized(f"{endpoint}: hevy refused the api key")
    if status == HTTPStatus.NOT_FOUND:
        return HevyNotFound(f"{endpoint}: not found")
    if HTTPStatus.BAD_REQUEST <= status < HTTPStatus.INTERNAL_SERVER_ERROR:
        return HevyBadRequest(status, _error_text(response))
    return HevyBadResponse(f"{endpoint}: unexpected status {status}")


def _error_text(response: httpx.Response) -> str | None:
    """Hevy's `error` field of a refused request (`{"error": ...}`), if it sent one."""
    try:
        data = response.json()
    except ValueError:
        return None
    error = data.get("error") if isinstance(data, dict) else None
    return error if isinstance(error, str) else None


def _template_id(endpoint: str, content: bytes) -> str:
    """The id in the answer to a created template. Hevy's document says `{"id": <integer>}`;
    public reports say the bare id as text (F13 of docs/log/P9.11-brief.md). Both are read,
    because a create cannot be undone: an answer that is not read would make a job create the
    template a second time. The body's text never goes into the error."""
    try:
        data: object = json.loads(content)
    except ValueError:
        data = content.decode("utf-8", errors="replace")
    found = data.get("id") if isinstance(data, dict) else data
    text = str(found).strip() if isinstance(found, int | str) else ""
    readable = (
        not isinstance(found, bool)
        and 0 < len(text) <= _MAX_ID_LENGTH
        and not any(char.isspace() for char in text)
    )
    if not readable:
        raise HevyBadResponse(f"{endpoint}: the answer holds no template id")
    return text


def describe_validation_error(exc: ValidationError) -> str:
    """Where the body differs from the model, without any value of the body: the client's error
    text, and the re-projection's for a stored copy (P9.15, A16)."""
    problems = [
        f"{'.'.join(str(part) for part in error['loc']) or 'body'} {error['type']}"
        for error in exc.errors(include_url=False, include_input=False, include_context=False)
    ]
    shown = ", ".join(problems[:_SHOWN_ERRORS])
    more = len(problems) - _SHOWN_ERRORS
    return f"{shown} (+{more} more)" if more > 0 else shown


def _timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("since must be timezone-aware")
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _segment(value: str) -> str:
    return quote(value, safe="")
