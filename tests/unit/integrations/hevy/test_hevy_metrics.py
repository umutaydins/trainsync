"""The Hevy metrics of spec item 7: per attempt, by endpoint template, never by an id.
`hevy_budget_used` is set by the Redis-backed budget, so its test is in
tests/integration/integrations/hevy/test_hevy_redis.py."""

from collections.abc import AsyncIterator

import httpx
import pytest
import respx
from prometheus_client import REGISTRY

from tests.support.hevy import API, KEY, WORKOUT_ID, Recorder, make_client, workout_json
from trainsync.core.settings import Settings
from trainsync.integrations.hevy.errors import HevyUnavailable

ENDPOINT = "GET /v1/workouts/{workoutId}"


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


def sample(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


@respx.mock
async def test_each_attempt_is_counted_and_timed_by_endpoint_template(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    respx.get(f"{API}/v1/workouts/{WORKOUT_ID}").mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json=workout_json())]
    )
    before_503 = sample("hevy_requests_total", endpoint=ENDPOINT, status="503")
    before_200 = sample("hevy_requests_total", endpoint=ENDPOINT, status="200")
    before_timed = sample("hevy_request_seconds_count", endpoint=ENDPOINT)

    await make_client(http, settings).workout(KEY, WORKOUT_ID)

    assert sample("hevy_requests_total", endpoint=ENDPOINT, status="503") == before_503 + 1
    assert sample("hevy_requests_total", endpoint=ENDPOINT, status="200") == before_200 + 1
    assert sample("hevy_request_seconds_count", endpoint=ENDPOINT) == before_timed + 2
    endpoints = {
        sample.labels.get("endpoint", "")
        for metric in REGISTRY.collect()
        if metric.name.startswith("hevy_request")
        for sample in metric.samples
    }
    assert not any(WORKOUT_ID in endpoint for endpoint in endpoints)


@respx.mock
async def test_network_errors_are_counted_as_error(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    respx.get(f"{API}/v1/workouts/{WORKOUT_ID}").mock(side_effect=httpx.ConnectError("refused"))
    before = sample("hevy_requests_total", endpoint=ENDPOINT, status="error")
    with pytest.raises(HevyUnavailable):
        await make_client(http, settings).workout(KEY, WORKOUT_ID)
    assert sample("hevy_requests_total", endpoint=ENDPOINT, status="error") == before + 4


@respx.mock
async def test_retries_are_counted(http: httpx.AsyncClient, settings: Settings) -> None:
    respx.get(f"{API}/v1/workouts/{WORKOUT_ID}").mock(return_value=httpx.Response(503))
    before = sample("hevy_retries_total")
    recorder = Recorder()
    with pytest.raises(HevyUnavailable):
        await make_client(http, settings, recorder=recorder).workout(KEY, WORKOUT_ID)
    assert sample("hevy_retries_total") == before + 3
    assert len(recorder.sleeps) == 3
