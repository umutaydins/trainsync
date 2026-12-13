"""P9.11, acceptance 2: 401 → `HevyUnauthorized` with no retry; a 5xx or a network error on a
read or an update is retried at most 4 times; a create is not sent a second time once it was
sent; a 429 closes the window and the next call is refused locally until `retry_at` (injected
clock, recorded sleeps)."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import pytest
import respx

from tests.support.hevy import (
    API,
    KEY,
    ROUTINE_ID,
    WORKOUT_ID,
    ManualClock,
    MemoryBudget,
    Recorder,
    make_client,
    routine_response_json,
    workout_json,
)
from trainsync.core.settings import Settings
from trainsync.integrations.hevy.errors import (
    HevyBadRequest,
    HevyNotFound,
    HevyRateLimited,
    HevyUnauthorized,
    HevyUnavailable,
)
from trainsync.integrations.hevy.models import RoutineDraft, RoutineDraftExercise, RoutineDraftSet

WORKOUT_URL = f"{API}/v1/workouts/{WORKOUT_ID}"


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


def draft() -> RoutineDraft:
    return RoutineDraft(
        title="Day A",
        exercises=[
            RoutineDraftExercise(exercise_template_id="7E3A91C2", sets=[RoutineDraftSet(reps=5)])
        ],
    )


@respx.mock
async def test_401_raises_unauthorized_without_retry(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    route = respx.get(WORKOUT_URL).mock(return_value=httpx.Response(401))
    recorder = Recorder()
    with pytest.raises(HevyUnauthorized):
        await make_client(http, settings, recorder=recorder).workout(KEY, WORKOUT_ID)
    assert route.call_count == 1
    assert recorder.sleeps == []


@pytest.mark.parametrize("status", [500, 502, 503, 504])
@respx.mock
async def test_5xx_is_retried_at_most_four_times(
    status: int, http: httpx.AsyncClient, settings: Settings
) -> None:
    route = respx.get(WORKOUT_URL).mock(return_value=httpx.Response(status))
    recorder = Recorder()
    with pytest.raises(HevyUnavailable):
        await make_client(http, settings, recorder=recorder).workout(KEY, WORKOUT_ID)
    assert route.call_count == 4
    assert len(recorder.sleeps) == 3
    for attempt, delay in enumerate(recorder.sleeps):
        assert 0 <= delay <= 0.5 * 2**attempt


@pytest.mark.parametrize(
    "failure",
    [httpx.ConnectError("refused"), httpx.ReadTimeout("slow")],
    ids=["connect", "read-timeout"],
)
@respx.mock
async def test_network_error_is_retried_at_most_four_times(
    failure: Exception, http: httpx.AsyncClient, settings: Settings
) -> None:
    route = respx.get(WORKOUT_URL).mock(side_effect=failure)
    recorder = Recorder()
    with pytest.raises(HevyUnavailable):
        await make_client(http, settings, recorder=recorder).workout(KEY, WORKOUT_ID)
    assert route.call_count == 4
    assert len(recorder.sleeps) == 3


@respx.mock
async def test_transient_failure_then_success_returns_the_answer(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    route = respx.get(WORKOUT_URL).mock(
        side_effect=[
            httpx.Response(503),
            httpx.ReadTimeout("slow"),
            httpx.Response(200, json=workout_json()),
        ]
    )
    recorder = Recorder()
    workout = await make_client(http, settings, recorder=recorder).workout(KEY, WORKOUT_ID)
    assert workout.id == WORKOUT_ID
    assert route.call_count == 3
    assert len(recorder.sleeps) == 2


@pytest.mark.parametrize(
    ("status", "error"),
    [(400, HevyBadRequest), (403, HevyBadRequest), (404, HevyNotFound), (422, HevyBadRequest)],
)
@respx.mock
async def test_other_4xx_is_not_retried(
    status: int, error: type[Exception], http: httpx.AsyncClient, settings: Settings
) -> None:
    route = respx.get(WORKOUT_URL).mock(return_value=httpx.Response(status))
    with pytest.raises(error):
        await make_client(http, settings).workout(KEY, WORKOUT_ID)
    assert route.call_count == 1


@respx.mock
async def test_bad_request_keeps_hevys_error_out_of_the_message(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    body = {"error": "routine-limit-exceeded", "message": "Free accounts are limited."}
    respx.post(f"{API}/v1/routines").mock(return_value=httpx.Response(403, json=body))
    with pytest.raises(HevyBadRequest) as exc_info:
        await make_client(http, settings).create_routine(KEY, draft())
    assert exc_info.value.status_code == 403
    assert exc_info.value.error == "routine-limit-exceeded"
    assert "routine-limit" not in str(exc_info.value)


@respx.mock
async def test_429_closes_the_window_and_the_next_call_waits_until_retry_at(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    clock = ManualClock()  # 12:07, in the window 12:05-12:10
    recorder = Recorder(clock=clock)
    budget = MemoryBudget(clock)
    client = make_client(http, settings, recorder=recorder, budget=budget)
    route = respx.get(WORKOUT_URL).mock(
        side_effect=[httpx.Response(429), httpx.Response(200, json=workout_json())]
    )
    retry_at = datetime(2026, 10, 17, 12, 10, tzinfo=UTC)

    with pytest.raises(HevyRateLimited) as first:
        await client.workout(KEY, WORKOUT_ID, priority="high")
    assert first.value.retry_at == retry_at
    assert route.call_count == 1
    assert recorder.sleeps == []

    clock.now = retry_at.replace(minute=9, second=59)
    with pytest.raises(HevyRateLimited) as second:
        await client.workout(KEY, WORKOUT_ID, priority="high")
    assert second.value.retry_at == retry_at
    assert route.call_count == 1  # refused here, never reached Hevy

    clock.now = retry_at
    assert (await client.workout(KEY, WORKOUT_ID, priority="high")).id == WORKOUT_ID
    assert route.call_count == 2


@pytest.mark.parametrize(
    "failure",
    [httpx.Response(503), httpx.ReadTimeout("slow")],
    ids=["503", "read-timeout"],
)
@respx.mock
async def test_create_is_sent_once_when_it_may_have_arrived(
    failure: Exception | httpx.Response, http: httpx.AsyncClient, settings: Settings
) -> None:
    route = respx.post(f"{API}/v1/routines").mock(side_effect=[failure])
    recorder = Recorder()
    with pytest.raises(HevyUnavailable):
        await make_client(http, settings, recorder=recorder).create_routine(KEY, draft())
    assert route.call_count == 1
    assert recorder.sleeps == []


@pytest.mark.parametrize(
    "failure",
    [httpx.ConnectError("refused"), httpx.ConnectTimeout("slow"), httpx.PoolTimeout("busy")],
    ids=["connect", "connect-timeout", "pool-timeout"],
)
@respx.mock
async def test_create_is_retried_when_it_was_never_sent(
    failure: Exception, http: httpx.AsyncClient, settings: Settings
) -> None:
    route = respx.post(f"{API}/v1/routines").mock(
        side_effect=[failure, httpx.Response(201, json=routine_response_json())]
    )
    recorder = Recorder()
    routine = await make_client(http, settings, recorder=recorder).create_routine(KEY, draft())
    assert routine.id == ROUTINE_ID
    assert route.call_count == 2
    assert len(recorder.sleeps) == 1


@respx.mock
async def test_update_keeps_the_full_retry_policy(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    route = respx.put(f"{API}/v1/routines/{ROUTINE_ID}").mock(
        side_effect=[
            httpx.Response(503),
            httpx.ReadTimeout("slow"),
            httpx.Response(200, json=routine_response_json()),
        ]
    )
    recorder = Recorder()
    client = make_client(http, settings, recorder=recorder)
    assert (await client.update_routine(KEY, ROUTINE_ID, draft())).id == ROUTINE_ID
    assert route.call_count == 3
