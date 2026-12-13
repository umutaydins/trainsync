"""P9.14 spec item 7: the workout answers of `/v1/training` carry `source` and, for a Hevy
workout, the counts of its sets that were not imported, each user's own."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, signed_in
from tests.support.hevy_connections import KEY_1, KEY_2, connect_hevy
from tests.support.hevy_links import builtin_id
from tests.support.hevy_workouts import hevy_workout_json, store_hevy_workout
from trainsync.core.crypto import TokenCipher
from trainsync.modules.training.repository import SetValues, WorkoutRepository

DONE = datetime(2026, 11, 2, 17, 30, tzinfo=UTC)
ALICE_SKIPPED = {"not_projected_type": 2, "untracked": 1}
BOB_SKIPPED = {"no_reps": 4}


async def _hevy_workout(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    account: Account,
    key: str,
    skipped: dict[str, int],
) -> int:
    """The account connected, with one imported workout of two bench sets."""
    await connect_hevy(sessionmaker, cipher, account.id, hevy_user_id=f"hevy-{account.id}", key=key)
    bench = await builtin_id(sessionmaker, "bench-press")
    sets = [
        SetValues(exercise_id=bench, set_index=i, reps=8, weight_kg=Decimal(60), completed_at=DONE)
        for i in range(2)
    ]
    raw = hevy_workout_json(f"0d3c2b1a-0000-4000-8000-{account.id:012d}", title="Push")
    return await store_hevy_workout(sessionmaker, account.id, raw, skipped=skipped, sets=sets)


async def _ok(response: httpx.Response, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


def _fields(body: dict[str, Any]) -> tuple[object, ...]:
    return body["id"], body["source"], body["skipped_sets"], body["set_count"]


async def test_list_and_detail_carry_the_source_and_the_skip_counts(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    alice_hevy = await _hevy_workout(sessionmaker, cipher, alice, KEY_1, ALICE_SKIPPED)
    bob_hevy = await _hevy_workout(sessionmaker, cipher, bob, KEY_2, BOB_SKIPPED)
    async with signed_in(app, alice) as api:
        started = await _ok(
            await api.put(
                "/v1/training/workouts/7c9e6679-7425-40de-944b-e07fc1f90ae7",
                json={"started_at": "2026-11-03T17:00:00Z"},
            ),
            201,
        )
        app_workout = started["id"]
        assert _fields(started) == (app_workout, "app", {}, 0)
        finished = await _ok(await api.post(f"/v1/training/workouts/{app_workout}/finish", json={}))
        assert _fields(finished) == (app_workout, "app", {}, 0)
        page = await _ok(await api.get("/v1/training/workouts"))
        assert [_fields(item) for item in page["items"]] == [
            (app_workout, "app", {}, 0),
            (alice_hevy, "hevy", ALICE_SKIPPED, 2),
        ]
        detail = await _ok(await api.get(f"/v1/training/workouts/{alice_hevy}"))
        assert _fields(detail) == (alice_hevy, "hevy", ALICE_SKIPPED, 2)
        assert detail["notes"] == "Push"
    async with signed_in(app, bob) as api:
        page = await _ok(await api.get("/v1/training/workouts"))
        assert [_fields(item) for item in page["items"]] == [(bob_hevy, "hevy", BOB_SKIPPED, 2)]
        detail = await _ok(await api.get(f"/v1/training/workouts/{bob_hevy}"))
        assert _fields(detail) == (bob_hevy, "hevy", BOB_SKIPPED, 2)


async def test_a_hevy_workout_with_nothing_skipped_has_no_counts(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    workout = await _hevy_workout(sessionmaker, cipher, alice, KEY_1, {})
    async with signed_in(app, alice) as api:
        detail = await _ok(await api.get(f"/v1/training/workouts/{workout}"))
    assert _fields(detail) == (workout, "hevy", {}, 2)


async def test_the_skip_counts_are_read_for_the_caller_only(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    """ADR 0035: given another user's workout id too, the read answers only the caller's."""
    alice_hevy = await _hevy_workout(sessionmaker, cipher, alice, KEY_1, ALICE_SKIPPED)
    bob_hevy = await _hevy_workout(sessionmaker, cipher, bob, KEY_2, BOB_SKIPPED)
    async with sessionmaker() as session:
        mine = await WorkoutRepository(session, alice.id).skipped_sets([alice_hevy, bob_hevy])
        theirs = await WorkoutRepository(session, bob.id).skipped_sets([alice_hevy, bob_hevy])
        none = await WorkoutRepository(session, alice.id).skipped_sets([])
    assert mine == {alice_hevy: ALICE_SKIPPED}
    assert theirs == {bob_hevy: BOB_SKIPPED}
    assert none == {}
