"""The Hevy client's own instance of the shared circuit breaker (ADR 0040, ADR 0005)."""

from collections.abc import AsyncIterator
from datetime import timedelta

import httpx
import pytest
import respx
from prometheus_client import REGISTRY
from structlog.testing import capture_logs

from tests.support.hevy import API, KEY, NOW, WORKOUT_ID, Recorder, make_client, workout_json
from trainsync.core.metrics import STRAVA_CIRCUIT_STATE
from trainsync.core.settings import Settings
from trainsync.integrations.hevy.budget import Allowance
from trainsync.integrations.hevy.errors import (
    HevyCircuitOpen,
    HevyError,
    HevyRateLimited,
    HevyUnavailable,
)
from trainsync.integrations.resilience.breaker import BreakerState
from trainsync.integrations.strava.breaker import CircuitBreaker as StravaBreaker
from trainsync.integrations.strava.errors import StravaUnavailable

WORKOUT_URL = f"{API}/v1/workouts/{WORKOUT_ID}"


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


@respx.mock
async def test_exhausted_retries_open_the_hevy_circuit_and_stop_calls(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    route = respx.get(WORKOUT_URL).mock(return_value=httpx.Response(503))
    client = make_client(http, settings)
    for _ in range(settings.hevy_breaker_failure_threshold):
        with pytest.raises(HevyUnavailable):
            await client.workout(KEY, WORKOUT_ID)
    assert client.breaker_state is BreakerState.OPEN
    calls = route.call_count
    assert calls == 4 * settings.hevy_breaker_failure_threshold

    with pytest.raises(HevyCircuitOpen) as exc_info:
        await client.workout(KEY, WORKOUT_ID)
    assert route.call_count == calls  # failed fast, no request
    assert (exc_info.value.retry_at - NOW).total_seconds() == settings.hevy_breaker_cooldown_s


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(400),
        httpx.Response(401),
        httpx.Response(403),
        httpx.Response(404),
        httpx.Response(429),
        httpx.Response(200, content=b"not json"),
    ],
    ids=["400", "401", "403", "404", "429", "unreadable-body"],
)
@respx.mock
async def test_answers_never_open_the_hevy_circuit(
    answer: httpx.Response, http: httpx.AsyncClient, settings: Settings
) -> None:
    route = respx.get(WORKOUT_URL).mock(return_value=answer)
    client = make_client(http, settings)  # the recorder's budget never closes a window
    for _ in range(3 * settings.hevy_breaker_failure_threshold):
        with pytest.raises(HevyError) as exc_info:
            await client.workout(KEY, WORKOUT_ID)
        assert not isinstance(exc_info.value, HevyCircuitOpen | HevyUnavailable)
    assert client.breaker_state is BreakerState.CLOSED
    assert route.call_count == 3 * settings.hevy_breaker_failure_threshold


@respx.mock
async def test_budget_denial_does_not_touch_the_breaker(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    route = respx.get(WORKOUT_URL).mock(return_value=httpx.Response(503))
    recorder = Recorder()
    client = make_client(http, settings, recorder=recorder)
    for _ in range(settings.hevy_breaker_failure_threshold - 1):
        with pytest.raises(HevyUnavailable):
            await client.workout(KEY, WORKOUT_ID)
    calls = route.call_count

    recorder.deny = Allowance(False, NOW)
    for _ in range(3):
        with pytest.raises(HevyRateLimited):
            await client.workout(KEY, WORKOUT_ID)
    assert route.call_count == calls
    assert client.breaker_state is BreakerState.CLOSED

    # Neither a failure nor a success: one more failure opens the circuit.
    recorder.deny = None
    with pytest.raises(HevyUnavailable):
        await client.workout(KEY, WORKOUT_ID)
    assert client.breaker_state is BreakerState.OPEN


@respx.mock
async def test_hevy_breaker_leaves_the_strava_gauge_alone(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    respx.get(WORKOUT_URL).mock(return_value=httpx.Response(503))
    STRAVA_CIRCUIT_STATE.set(0)
    client = make_client(http, settings)
    for _ in range(settings.hevy_breaker_failure_threshold):
        with pytest.raises(HevyUnavailable):
            await client.workout(KEY, WORKOUT_ID)
    assert client.breaker_state is BreakerState.OPEN
    assert REGISTRY.get_sample_value("strava_circuit_state") == 0


@respx.mock
async def test_hevy_breaker_lines_carry_breaker_hevy(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    respx.get(WORKOUT_URL).mock(
        side_effect=[httpx.Response(503)] * 4 * settings.hevy_breaker_failure_threshold
        + [httpx.Response(200, json=workout_json())]
    )
    client = make_client(http, settings)
    with capture_logs() as logs:
        for _ in range(settings.hevy_breaker_failure_threshold):
            with pytest.raises(HevyUnavailable):
                await client.workout(KEY, WORKOUT_ID)
    (opened,) = [line for line in logs if line["event"] == "circuit_opened"]
    assert opened["log_level"] == "warning"
    assert opened["breaker"] == "hevy"
    assert opened["failures"] == settings.hevy_breaker_failure_threshold
    assert opened["retry_at"] == NOW + timedelta(seconds=settings.hevy_breaker_cooldown_s)


async def test_strava_breaker_lines_have_no_breaker_field() -> None:
    breaker = StravaBreaker(failure_threshold=1)
    with capture_logs() as logs, pytest.raises(StravaUnavailable):
        async with breaker.guard():
            raise StravaUnavailable("503")
    (opened,) = [line for line in logs if line["event"] == "circuit_opened"]
    assert set(opened) == {"event", "log_level", "failures", "retry_at"}
