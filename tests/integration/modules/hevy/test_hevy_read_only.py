"""P9.14 spec item 7, acceptance row 5: a Hevy workout cannot be changed through `/v1/training`
(`409 managed_by_hevy`); an app workout still can (ADR 0040, "Read-only"). Another user's Hevy
workout is 404 (ADR 0035), and the start by client id and the check-in are not refused (A18)."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
import structlog
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, signed_in
from tests.support.hevy_connections import KEY_1, connect_hevy, queued
from tests.support.hevy_links import builtin_id
from tests.support.hevy_workouts import (
    hevy_workout_json,
    rows_of,
    set_ids_of,
    store_hevy_workout,
)
from trainsync.core.crypto import TokenCipher
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.training.repository import SetValues

DONE = datetime(2026, 11, 2, 17, 30, tzinfo=UTC)
REFUSED = {"detail": "managed_by_hevy"}


@dataclass(frozen=True, slots=True)
class Write:
    """One write route of a workout or its sets, and what it answers on an app workout."""

    method: str
    path: str  # `{workout}` and `{set}` filled in per request
    with_set_body: bool
    allowed: int


WRITES = [
    Write("PUT", "/v1/training/workouts/{workout}/sets/{new_set}", True, 201),
    Write("DELETE", "/v1/training/workouts/{workout}/sets/{set}", False, 204),
    Write("POST", "/v1/training/workouts/{workout}/finish", False, 200),
    Write("DELETE", "/v1/training/workouts/{workout}", False, 204),
]
WRITE_IDS = ["put set", "delete set", "finish", "delete workout"]


@dataclass(frozen=True, slots=True)
class Target:
    workout_id: int
    set_id: uuid.UUID


async def _hevy_workout(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, account: Account
) -> Target:
    """The account connected, with one imported workout of two bench sets."""
    await connect_hevy(
        sessionmaker, cipher, account.id, hevy_user_id=f"hevy-{account.id}", key=KEY_1
    )
    bench = await builtin_id(sessionmaker, "bench-press")
    sets = [
        SetValues(exercise_id=bench, set_index=i, reps=8, weight_kg=Decimal(60), completed_at=DONE)
        for i in range(2)
    ]
    raw = hevy_workout_json("0d3c2b1a-0000-4000-8000-00000000a11c", title="Push")
    workout_id = await store_hevy_workout(
        sessionmaker, account.id, raw, skipped={"untracked": 1}, sets=sets
    )
    return Target(workout_id, (await set_ids_of(sessionmaker, account.id, workout_id))[0])


def _set_body(bench: int) -> dict[str, object]:
    return {
        "exercise_id": bench,
        "set_index": 5,
        "reps": 6,
        "weight_kg": "70",
        "completed_at": "2026-11-03T17:20:00Z",
    }


async def _app_workout(api: httpx.AsyncClient, bench: int) -> Target:
    """An app workout with one set, logged through the API."""
    started = await api.put(
        f"/v1/training/workouts/{uuid.uuid4()}", json={"started_at": "2026-11-03T17:00:00Z"}
    )
    assert started.status_code == 201, started.text
    workout_id = started.json()["id"]
    set_id = uuid.uuid4()
    logged = await api.put(
        f"/v1/training/workouts/{workout_id}/sets/{set_id}", json=_set_body(bench)
    )
    assert logged.status_code == 201, logged.text
    return Target(workout_id, set_id)


async def _send(api: httpx.AsyncClient, write: Write, target: Target, bench: int) -> httpx.Response:
    path = write.path.format(workout=target.workout_id, set=target.set_id, new_set=uuid.uuid4())
    body: dict[str, Any] | None = _set_body(bench) if write.with_set_body else None
    if write.method == "POST":
        body = {"notes": "edited here"}
    return await api.request(write.method, path, json=body)


@pytest.mark.parametrize("write", WRITES, ids=WRITE_IDS)
async def test_every_write_of_a_hevy_workout_is_409(
    write: Write,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    hevy = await _hevy_workout(sessionmaker, cipher, alice)
    bench = await builtin_id(sessionmaker, "bench-press")
    async with signed_in(app, alice) as api:
        mine = await _app_workout(api, bench)
        rows = await rows_of(sessionmaker, alice.id)
        jobs = await queued(app)

        with structlog.testing.capture_logs() as entries:
            refused = await _send(api, write, hevy, bench)
        assert refused.status_code == 409, refused.text
        assert refused.json() == REFUSED
        # The workout, its sets and its raw row unchanged, and no coach job queued.
        assert await rows_of(sessionmaker, alice.id) == rows
        assert await queued(app) == jobs
        (line,) = [e for e in entries if e["event"] == "workout_write_refused"]
        assert {k: v for k, v in line.items() if k != "event"} == {
            "log_level": "info",
            "user_id": alice.id,
            "workout_id": hevy.workout_id,
            "status": 409,
            "outcome": "managed_by_hevy",
        }

        allowed = await _send(api, write, mine, bench)
        assert allowed.status_code == write.allowed, allowed.text


@pytest.fixture
async def app_with_hevy_off(
    hevy_settings: Settings,
) -> AsyncIterator[FastAPI]:
    app = create_app(hevy_settings.model_copy(update={"hevy_enabled": False}))
    async with LifespanManager(app):
        yield app


@pytest.mark.parametrize("write", WRITES, ids=WRITE_IDS)
async def test_a_hevy_workout_stays_read_only_while_hevy_is_off(
    write: Write,
    app_with_hevy_off: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    hevy = await _hevy_workout(sessionmaker, cipher, alice)
    bench = await builtin_id(sessionmaker, "bench-press")
    rows = await rows_of(sessionmaker, alice.id)
    async with signed_in(app_with_hevy_off, alice) as api:
        refused = await _send(api, write, hevy, bench)
    assert refused.status_code == 409, refused.text
    assert refused.json() == REFUSED
    assert await rows_of(sessionmaker, alice.id) == rows


async def test_another_user_s_hevy_workout_is_404(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    """Not yours comes before read-only: bob learns nothing of alice's workout (ADR 0035)."""
    hevy = await _hevy_workout(sessionmaker, cipher, alice)
    bench = await builtin_id(sessionmaker, "bench-press")
    rows = await rows_of(sessionmaker, alice.id)
    async with signed_in(app, bob) as api:
        for write in WRITES:
            answer = await _send(api, write, hevy, bench)
            assert answer.status_code == 404, (write.method, write.path, answer.text)
        assert (await api.get(f"/v1/training/workouts/{hevy.workout_id}")).status_code == 404
    assert await rows_of(sessionmaker, alice.id) == rows


async def test_a_start_with_a_hevy_workout_s_client_id_and_a_check_in_are_not_refused(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    """A repeated start changes nothing (ADR 0017), and a check-in may name a Hevy workout: it
    changes the check-in only (A18)."""
    hevy = await _hevy_workout(sessionmaker, cipher, alice)
    rows = await rows_of(sessionmaker, alice.id)
    (workout,) = rows["workouts"]
    async with signed_in(app, alice) as api:
        start = await api.put(
            f"/v1/training/workouts/{workout['client_id']}",
            json={"started_at": "2026-11-05T09:00:00Z", "notes": "not this"},
        )
        assert start.status_code == 200, start.text
        assert (start.json()["id"], start.json()["source"], start.json()["notes"]) == (
            hevy.workout_id,
            "hevy",
            "Push",
        )
        checkin = await api.put(
            "/v1/checkins/2026-11-02", json={"status": "done", "workout_id": hevy.workout_id}
        )
        assert checkin.status_code == 201, checkin.text
        assert checkin.json()["workout_id"] == hevy.workout_id
    assert await rows_of(sessionmaker, alice.id) == rows
