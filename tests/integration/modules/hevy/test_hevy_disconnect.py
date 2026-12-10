"""P9.12, ADR 0040 "Leaving": `DELETE /v1/me/hevy` ends access at once, `hevy_disconnect` removes
the connection and the user's Hevy workouts (P9.14), and nothing of another user is touched."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import structlog
from arq.worker import Worker
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_hevy.state import FakeHevyState
from tests.support.accounts import Account, create_user, signed_in
from tests.support.hevy_connections import (
    KEY_1,
    KEY_2,
    connect_hevy,
    connection_of,
    hevy_rows,
    queued,
)
from tests.support.hevy_links import (
    builtin_id,
    exercises_of,
    job_ctx,
    link_template,
    links_of,
    own_exercise,
)
from tests.support.hevy_workouts import hevy_workout_json, rows_of, store_hevy_workout
from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import redis_settings
from trainsync.core.settings import Settings
from trainsync.entrypoints.worker.settings import WorkerSettings
from trainsync.integrations.hevy.client import HevyClient
from trainsync.modules.hevy.models import HevyStatus, LinkOrigin
from trainsync.modules.hevy.tasks import hevy_disconnect
from trainsync.modules.training.models import Workout, WorkoutSet
from trainsync.modules.training.repository import SetValues

PATH = "/v1/me/hevy"
DISCONNECTING = {"status": "disconnecting", "deleted_at_hevy": False}
DONE_AT = datetime(2026, 11, 2, 17, 30, tzinfo=UTC)


async def _app_workout(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, exercise_id: int
) -> int:
    """A finished workout logged here, with one set; returns its id."""
    async with sessionmaker.begin() as session:
        workout = Workout(
            user_id=user_id,
            client_id=uuid.uuid4(),
            started_at=DONE_AT,
            ended_at=DONE_AT,
            notes="logged here",
        )
        session.add(workout)
        await session.flush()  # no relationship: the workout goes in before its set
        session.add(
            WorkoutSet(
                user_id=user_id,
                client_id=uuid.uuid4(),
                workout_id=workout.id,
                exercise_id=exercise_id,
                set_index=0,
                reps=5,
                weight_kg=Decimal("80.00"),
                completed_at=DONE_AT,
            )
        )
        return workout.id


async def _hevy_workout(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, exercise_id: int
) -> int:
    """An imported Hevy workout with one set and its raw row; returns its id."""
    one_set = SetValues(exercise_id, 0, 8, Decimal("60.00"), DONE_AT)
    raw = hevy_workout_json(f"0d3c2b1a-0000-4000-8000-{user_id:012d}", sets=1)
    return await store_hevy_workout(sessionmaker, user_id, raw, sets=[one_set])


def _ctx(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy: HevyClient,
    user_id: int,
    *,
    enabled: bool = True,
) -> dict[str, Any]:
    return job_ctx(sessionmaker, cipher, hevy, f"hevy-disconnect:{user_id}", enabled=enabled)


async def _run_worker(settings: Settings) -> None:
    """A burst worker as production builds it: the registered functions and `startup`."""
    worker = Worker(
        functions=WorkerSettings.functions,
        on_startup=WorkerSettings.on_startup,
        on_shutdown=WorkerSettings.on_shutdown,
        redis_settings=redis_settings(settings),
        ctx={"settings": settings},
        burst=True,
        poll_delay=0.01,
        handle_signals=False,
    )
    try:
        await worker.async_run()
    finally:
        await worker.close()


async def test_delete_marks_disconnecting_and_drops_the_key_at_once(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await connect_hevy(
        sessionmaker, cipher, alice.id, hevy_user_id=fake_hevy.account_number(1).id, key=KEY_1
    )
    async with signed_in(app, alice) as api:
        response = await api.delete(PATH)
        seen = await api.get(PATH)
    assert (response.status_code, response.json()) == (202, DISCONNECTING)
    assert (seen.status_code, seen.json()["status"]) == (200, "disconnecting")
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert connection.status == "disconnecting"
    assert await hevy_rows(sessionmaker, alice.id) == (1, 0)  # no key, before any job ran
    assert await queued(app) == [("hevy_disconnect", (alice.id,), f"hevy-disconnect:{alice.id}")]


async def test_the_job_removes_only_this_user_s_connection(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
) -> None:
    carol = await create_user(sessionmaker, "carol@example.com")
    # fake_hevy seeds two accounts; carol's is only a row here, the job calls nothing.
    accounts = [fake_hevy.account_number(1).id, fake_hevy.account_number(2).id, "hevy-of-carol"]
    await connect_hevy(sessionmaker, cipher, alice.id, hevy_user_id=accounts[0], key=KEY_1)
    await connect_hevy(
        sessionmaker,
        cipher,
        bob.id,
        hevy_user_id=accounts[1],
        key=KEY_2,
        status=HevyStatus.DISCONNECTING,
    )
    await connect_hevy(sessionmaker, cipher, carol.id, hevy_user_id=accounts[2], key="k3")
    # Each has a link to a built-in and one to an exercise the template sync made (P9.13), a
    # workout logged here and a Hevy workout with a set on the made exercise (P9.14).
    bench = await builtin_id(sessionmaker, "bench-press")
    made = {}
    app_workouts = {}
    for user in (alice, bob, carol):
        made[user.id] = await own_exercise(sessionmaker, user.id, f"hevy-own-{user.id}", "Made")
        await link_template(
            sessionmaker, user.id, "79D0BB3A", origin=LinkOrigin.BUILTIN, exercise_id=bench
        )
        await link_template(
            sessionmaker,
            user.id,
            f"own-{user.id}",
            origin=LinkOrigin.CREATED,
            exercise_id=made[user.id],
        )
        app_workouts[user.id] = await _app_workout(sessionmaker, user.id, bench)
        await _hevy_workout(sessionmaker, user.id, made[user.id])
    others = {user.id: await links_of(sessionmaker, user.id) for user in (bob, carol)}
    other_rows = {user.id: await rows_of(sessionmaker, user.id) for user in (bob, carol)}
    before = await rows_of(sessionmaker, alice.id)
    assert [len(rows) for rows in before.values()] == [2, 2, 1]
    kept = {
        "workouts": [r for r in before["workouts"] if r["id"] == app_workouts[alice.id]],
        "workout_sets": [
            r for r in before["workout_sets"] if r["workout_id"] == app_workouts[alice.id]
        ],
        "hevy_workouts": [],
    }
    async with signed_in(app, alice) as api:
        assert (await api.delete(PATH)).status_code == 202

    ctx = _ctx(sessionmaker, cipher, hevy_client, alice.id)
    assert await hevy_disconnect(ctx, alice.id) == "removed"

    assert await hevy_rows(sessionmaker, alice.id) == (0, 0)
    assert await hevy_rows(sessionmaker, bob.id) == (1, 0)  # its own job will remove it
    assert await hevy_rows(sessionmaker, carol.id) == (1, 1)
    # The links go with the connection; the exercise the sync made stays the user's (A7).
    assert await links_of(sessionmaker, alice.id) == {}
    assert [e["id"] for e in await exercises_of(sessionmaker, alice.id)] == [made[alice.id]]
    assert {user.id: await links_of(sessionmaker, user.id) for user in (bob, carol)} == others
    # The Hevy workout goes with its set and its raw row; the workout logged here stays.
    assert await rows_of(sessionmaker, alice.id) == kept
    assert {user.id: await rows_of(sessionmaker, user.id) for user in (bob, carol)} == other_rows
    others = await connection_of(sessionmaker, carol.id)
    assert others is not None
    assert others.status == "active"


async def test_the_job_twice_changes_nothing_and_does_not_fail(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
) -> None:
    for user, number in ((alice, 1), (bob, 2)):
        await connect_hevy(
            sessionmaker,
            cipher,
            user.id,
            hevy_user_id=fake_hevy.account_number(number).id,
            key=f"key-{number}",
            status=HevyStatus.DISCONNECTING,
        )
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice.id)
    assert await hevy_disconnect(ctx, alice.id) == "removed"
    assert await hevy_disconnect(ctx, alice.id) == "nothing_to_do"
    assert await hevy_rows(sessionmaker, alice.id) == (0, 0)
    assert await hevy_rows(sessionmaker, bob.id) == (1, 0)


async def test_the_job_leaves_a_connection_that_is_not_disconnecting(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """A late or repeated job after the user connected again removes nothing."""
    await connect_hevy(
        sessionmaker, cipher, alice.id, hevy_user_id=fake_hevy.account_number(1).id, key=KEY_1
    )
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice.id)
    assert await hevy_disconnect(ctx, alice.id) == "nothing_to_do"
    assert await hevy_rows(sessionmaker, alice.id) == (1, 1)


async def test_a_second_delete_answers_202_again_with_one_job(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await connect_hevy(
        sessionmaker, cipher, alice.id, hevy_user_id=fake_hevy.account_number(1).id, key=KEY_1
    )
    async with signed_in(app, alice) as api:
        first = await api.delete(PATH)
        second = await api.delete(PATH)
    assert (first.status_code, first.json()) == (202, DISCONNECTING)
    assert (second.status_code, second.json()) == (202, DISCONNECTING)
    assert await queued(app) == [("hevy_disconnect", (alice.id,), f"hevy-disconnect:{alice.id}")]


async def test_delete_without_a_connection_is_404(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await connect_hevy(
        sessionmaker, cipher, bob.id, hevy_user_id=fake_hevy.account_number(2).id, key=KEY_2
    )
    async with signed_in(app, alice) as api:
        missing = await api.delete(PATH)
        assert (missing.status_code, missing.json()) == (404, {"detail": "hevy_not_connected"})
        assert await queued(app) == []

        assert (await api.put(PATH, json={"api_key": KEY_1})).status_code == 201
        assert (await api.delete(PATH)).status_code == 202
        await hevy_disconnect(_ctx(sessionmaker, cipher, hevy_client, alice.id), alice.id)
        gone = [await api.get(PATH), await api.delete(PATH)]
        for answer in gone:
            assert (answer.status_code, answer.json()) == (404, {"detail": "hevy_not_connected"})
        again = await api.put(PATH, json={"api_key": KEY_1})  # connecting again is a new start
    assert again.status_code == 201, again.text
    assert await hevy_rows(sessionmaker, bob.id) == (1, 1)


async def test_the_worker_runs_the_queued_disconnect(
    app: FastAPI,
    hevy_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await connect_hevy(
        sessionmaker, cipher, alice.id, hevy_user_id=fake_hevy.account_number(1).id, key=KEY_1
    )
    async with signed_in(app, alice) as api:
        assert (await api.delete(PATH)).status_code == 202
    await _run_worker(hevy_settings)  # Hevy's address is `.invalid`: the job calls nothing
    assert await hevy_rows(sessionmaker, alice.id) == (0, 0)
    assert await queued(app) == []


async def test_a_second_disconnect_soon_after_the_first_is_queued(
    app: FastAPI,
    hevy_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
) -> None:
    """`hevy_disconnect` keeps no result (A10): arq would refuse the same job id for an hour."""
    async with signed_in(app, alice) as api:
        assert (await api.put(PATH, json={"api_key": KEY_1})).status_code == 201
        assert (await api.delete(PATH)).status_code == 202
        await _run_worker(hevy_settings)
        assert await hevy_rows(sessionmaker, alice.id) == (0, 0)
        assert (await api.put(PATH, json={"api_key": KEY_1})).status_code == 201
        assert (await api.delete(PATH)).status_code == 202
    disconnects = [job for job in await queued(app) if job[0] == "hevy_disconnect"]
    assert disconnects == [("hevy_disconnect", (alice.id,), f"hevy-disconnect:{alice.id}")]


async def test_the_job_s_log_lines_carry_job_id_and_user_id(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await connect_hevy(
        sessionmaker,
        cipher,
        alice.id,
        hevy_user_id=fake_hevy.account_number(1).id,
        key=KEY_1,
        status=HevyStatus.DISCONNECTING,
    )
    captured = structlog.testing.LogCapture()
    old = structlog.get_config()
    structlog.configure(processors=[structlog.contextvars.merge_contextvars, captured])
    try:
        await hevy_disconnect(_ctx(sessionmaker, cipher, hevy_client, alice.id), alice.id)
    finally:
        structlog.configure(**old)
    (line,) = [e for e in captured.entries if e["event"] == "hevy_disconnected"]
    assert line["job_id"] == f"hevy-disconnect:{alice.id}"
    assert line["job_name"] == "hevy_disconnect"
    assert line["user_id"] == alice.id
    assert line["removed"] is True


async def test_the_job_runs_while_hevy_is_off(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """It calls nothing at Hevy and ends a removal the user asked for (A6)."""
    await connect_hevy(
        sessionmaker,
        cipher,
        alice.id,
        hevy_user_id=fake_hevy.account_number(1).id,
        key=KEY_1,
        status=HevyStatus.DISCONNECTING,
    )
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice.id, enabled=False)
    assert await hevy_disconnect(ctx, alice.id) == "removed"
    assert await hevy_rows(sessionmaker, alice.id) == (0, 0)
