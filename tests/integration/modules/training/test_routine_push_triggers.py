"""P9.17 spec item 6, plan section 4.1: `training`'s routes queue the routine push by job name
(`hevy_push_routines`, job id `hevy-push:{user_id}`) after their commit, so `training` never
imports `hevy` (ADR 0033): an activation, a change of the active program (an edit or a revert
that wrote a version) and a workout this call finished. Nothing is queued while `HEVY_ENABLED` is
false; the job decides whether the user's push is on (A5, Q10). A queue that fails never fails
the route."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from tests.support.accounts import OWNER_ID, Account, create_user, signed_in
from tests.support.hevy_connections import queued
from trainsync.core import deps
from trainsync.core.jobs import ArqJobQueue
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.training.repository import ExerciseRepository

PROGRAMS = "/v1/training/programs"
WORKOUTS = "/v1/training/workouts"
PUSH = "hevy_push_routines"


async def _app(settings: Settings, hevy: bool) -> AsyncIterator[FastAPI]:
    app = create_app(settings.model_copy(update={"hevy_enabled": hevy}))
    async with LifespanManager(app):
        yield app


@pytest.fixture
async def app(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    async for app in _app(integration_settings, True):
        yield app


@pytest.fixture
async def alice(sessionmaker: async_sessionmaker[AsyncSession]) -> Account:
    return await create_user(sessionmaker, "alice@example.com")


@pytest.fixture
async def bob(sessionmaker: async_sessionmaker[AsyncSession]) -> Account:
    return await create_user(sessionmaker, "bob@example.com")


async def _bench(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    async with sessionmaker() as session:
        found = await ExerciseRepository(session, OWNER_ID).by_slug("bench-press")
    assert found is not None
    return found.id


def _body(bench: int, sets: int = 3, days: int = 2) -> dict[str, object]:
    planned = {"exercise_id": bench, "sets": sets, "rep_min": 8, "rep_max": 12, "rest_seconds": 90}
    return {
        "name": "Strength Block",
        "goal": "strength",
        "weeks": 8,
        "days": [{"name": f"Day {n}", "exercises": [planned]} for n in range(1, days + 1)],
    }


async def _program(api: httpx.AsyncClient, bench: int, *, active: bool) -> int:
    created = await api.post(PROGRAMS, json=_body(bench))
    assert created.status_code == 201, created.text
    program_id: int = created.json()["id"]
    if active:
        activated = await api.post(f"{PROGRAMS}/{program_id}/activate")
        assert activated.status_code == 200, activated.text
    return program_id


async def _pushes(app: FastAPI) -> list[tuple[tuple[object, ...], str]]:
    """The queued routine pushes: (args, job id)."""
    return [(args, job_id) for function, args, job_id in await queued(app) if function == PUSH]


async def _clear(app: FastAPI) -> None:
    """Every queued job dropped: what the steps before the one under test queued."""
    queue: ArqJobQueue = app.state.job_queue
    await queue.pool.flushdb()


Action = Callable[[httpx.AsyncClient, int, FastAPI], Awaitable[httpx.Response]]


async def _activate(api: httpx.AsyncClient, bench: int, app: FastAPI) -> httpx.Response:
    program_id = await _program(api, bench, active=False)
    await _clear(app)
    return await api.post(f"{PROGRAMS}/{program_id}/activate")


async def _put(api: httpx.AsyncClient, bench: int, app: FastAPI) -> httpx.Response:
    program_id = await _program(api, bench, active=True)
    await _clear(app)
    return await api.put(f"{PROGRAMS}/{program_id}", json=_body(bench, sets=4))


async def _revert(api: httpx.AsyncClient, bench: int, app: FastAPI) -> httpx.Response:
    program_id = await _program(api, bench, active=True)
    edited = await api.put(f"{PROGRAMS}/{program_id}", json=_body(bench, sets=4))
    assert edited.status_code == 200, edited.text
    await _clear(app)
    return await api.post(f"{PROGRAMS}/{program_id}/revert", json={"version": 1})


async def _finish(api: httpx.AsyncClient, bench: int, app: FastAPI) -> httpx.Response:
    started = await api.put(f"{WORKOUTS}/{uuid.uuid4()}", json={})
    assert started.status_code == 201, started.text
    await _clear(app)
    return await api.post(f"{WORKOUTS}/{started.json()['id']}/finish", json={})


ACTIONS: dict[str, Action] = {
    "activate": _activate,
    "put": _put,
    "revert": _revert,
    "finish": _finish,
}


@pytest.mark.parametrize("case", list(ACTIONS))
async def test_each_route_queues_the_push(
    case: str,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
) -> None:
    """After the route, alice's push is queued under her job id, and nobody else's."""
    bench = await _bench(sessionmaker)
    async with signed_in(app, bob) as api:
        await _program(api, bench, active=True)
    async with signed_in(app, alice) as api:
        answer = await ACTIONS[case](api, bench, app)
    assert answer.status_code == 200, answer.text
    assert await _pushes(app) == [((alice.id,), f"hevy-push:{alice.id}")]


async def _inactive_put(api: httpx.AsyncClient, bench: int, app: FastAPI) -> httpx.Response:
    program_id = await _program(api, bench, active=False)
    await _clear(app)
    return await api.put(f"{PROGRAMS}/{program_id}", json=_body(bench, sets=4))


async def _same_put(api: httpx.AsyncClient, bench: int, app: FastAPI) -> httpx.Response:
    program_id = await _program(api, bench, active=True)
    await _clear(app)
    return await api.put(f"{PROGRAMS}/{program_id}", json=_body(bench))


async def _second_finish(api: httpx.AsyncClient, bench: int, app: FastAPI) -> httpx.Response:
    started = await api.put(f"{WORKOUTS}/{uuid.uuid4()}", json={})
    assert started.status_code == 201, started.text
    finish = f"{WORKOUTS}/{started.json()['id']}/finish"
    assert (await api.post(finish, json={})).status_code == 200
    await _clear(app)
    return await api.post(finish, json={"notes": "good"})


QUIET: dict[str, tuple[Action, bool]] = {
    "an inactive program's put": (_inactive_put, True),
    "a put that changes nothing": (_same_put, True),
    "a second finish": (_second_finish, True),
    "hevy off": (_activate, False),
}


@pytest.mark.parametrize("case", list(QUIET))
async def test_no_push_is_queued(
    case: str,
    integration_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
) -> None:
    """The route answers as before and queues no push: nothing for Hevy changed, or Hevy is
    off."""
    action, hevy = QUIET[case]
    bench = await _bench(sessionmaker)
    async for app in _app(integration_settings, hevy):
        async with signed_in(app, alice) as api:
            answer = await action(api, bench, app)
        assert answer.status_code == 200, answer.text
        assert await _pushes(app) == []


class _BrokenQueue:
    async def enqueue_hevy_push_routines(self, user_id: int) -> bool:
        raise ConnectionError("redis is down")


@pytest.mark.parametrize("case", list(ACTIONS))
async def test_a_failed_enqueue_does_not_fail_the_route(
    case: str,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
) -> None:
    """Best effort: the route answers 200 and a `warning` names the user and the error's type,
    never its text."""
    bench = await _bench(sessionmaker)
    app.dependency_overrides[deps.get_job_queue] = _BrokenQueue
    async with signed_in(app, alice) as api:
        with capture_logs() as logs:
            answer = await ACTIONS[case](api, bench, app)
    assert answer.status_code == 200, answer.text
    lines = [e for e in logs if e["event"] == "hevy_push_not_queued"]
    # One per route that queues it: the steps before the one under test queue it too.
    assert (
        lines
        == [
            {
                "event": "hevy_push_not_queued",
                "log_level": "warning",
                "user_id": alice.id,
                "error": "ConnectionError",
            }
        ]
        * {"activate": 1, "put": 2, "revert": 3, "finish": 1}[case]
    )
