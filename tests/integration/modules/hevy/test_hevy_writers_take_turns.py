"""A39 of the P9.14 brief: one user's Hevy writers take turns. Every transaction that writes a
user's links, Hevy workouts, their sets or an exercise made for a link takes the user's connection
first and exclusively (`lock_live`) and holds it until it ends: the apply, the re-projection, the
template sync's write and the re-link route. A second writer of that user waits at the connection,
before it holds any other row, and goes on when the first ends; a writer of another user does not
wait. A disconnect waits for a writer too.

Two writers of one user that ran side by side deadlocked: the import's apply held the user's
`user_data_versions` row (bumped by a trigger of migration 0018) and waited for the exercise a
re-projection was making for a `pending` link, which waited for that version row
(`docs/log/P9.14.md`, part 6). P9.15 adds the job that links a Hevy workout to its Strava twin
(`hevy_match_activities`, A23 of docs/log/P9.15-brief.md), P9.16 the write of the body read
(`store_body`, R4 of docs/log/P9.16-brief.md)."""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from arq.worker import Worker
from fastapi import FastAPI
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.support.accounts import OWNER_ID, Account, signed_in
from tests.support.factories import create_athlete
from tests.support.fake_server import run_fake_hevy
from tests.support.hevy import NOW
from tests.support.hevy_body import body_rows_of, change_body
from tests.support.hevy_connections import KEY_1, KEY_2, connect_hevy
from tests.support.hevy_links import builtin_id, link_template
from tests.support.hevy_workouts import hevy_set, hevy_workout_with
from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import (
    ArqJobQueue,
    create_arq_redis,
    enqueue_hevy_activity_match,
    redis_settings,
)
from trainsync.core.settings import Settings
from trainsync.entrypoints.worker.settings import WorkerSettings
from trainsync.integrations.hevy.models import ExerciseTemplate, Workout
from trainsync.modules.activities.models import Activity
from trainsync.modules.body.models import MeasurementKind
from trainsync.modules.body.repository import DayValue, HevyDaysWritten
from trainsync.modules.hevy.apply import AppliedEvent, apply_deleted, apply_updated
from trainsync.modules.hevy.body import store_body
from trainsync.modules.hevy.match import STRAVA_MATCH_WINDOW, match_activities
from trainsync.modules.hevy.models import HevyConnection, HevyRoutine, LinkOrigin
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.hevy.reproject import Reprojected, reproject
from trainsync.modules.hevy.routine_push import _write as push_write
from trainsync.modules.hevy.tasks import HEVY_CTX_KEY, HevyDeps
from trainsync.modules.hevy.templates import store_templates
from trainsync.modules.training.models import Workout as WorkoutRow
from trainsync.modules.training.repository import ExerciseRepository

BENCH = "79D0BB3A"  # the built-in bench press
W1 = "0d3c2b1a-0000-4000-8000-0000000000a1"  # imported before the test
W2 = "0d3c2b1a-0000-4000-8000-0000000000b2"  # new at Hevy
# A template the user made at Hevy: the template sync links it and makes its exercise.
CABLE_FLY = ExerciseTemplate(
    id="900003",
    title="Cable Fly",
    type="weight_reps",
    primary_muscle_group="chest",
    equipment="machine",
    is_custom=True,
)

Writer = Callable[[int], Awaitable[object]]


def _workout(workout_id: str) -> Workout:
    return Workout.model_validate(
        hevy_workout_with(workout_id, [(BENCH, [hevy_set(0), hevy_set(1, weight_kg=62.5)])])
    )


async def _connected(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, user: Account, key: str
) -> None:
    """Connected, the bench linked to the built-in, and one Hevy workout imported."""
    await connect_hevy(sessionmaker, cipher, user.id, hevy_user_id=f"hevy-{user.id}", key=key)
    bench = await builtin_id(sessionmaker, "bench-press")
    await link_template(sessionmaker, user.id, BENCH, origin=LinkOrigin.BUILTIN, exercise_id=bench)
    applied = await apply_updated(sessionmaker, user.id, _workout(W1), NOW)
    assert applied.event is AppliedEvent.UPDATED


def _writers(
    sessionmaker: async_sessionmaker[AsyncSession], apis: dict[int, httpx.AsyncClient]
) -> dict[str, tuple[Writer, object]]:
    """Each kind of writer A39 names, and the disconnect, with what it answers once it ran."""

    async def apply_new(user_id: int) -> object:
        return (await apply_updated(sessionmaker, user_id, _workout(W2), NOW)).event

    async def apply_delete(user_id: int) -> object:
        return (await apply_deleted(sessionmaker, user_id, W1, None)).event

    async def reprojection(user_id: int) -> object:
        return await reproject(sessionmaker, user_id, None, NOW)

    async def template_sync(user_id: int) -> object:
        stored = await store_templates(sessionmaker, user_id, [CABLE_FLY], NOW)
        return None if stored is None else (stored.added, stored.created)

    async def relink(user_id: int) -> object:
        path = f"/v1/me/hevy/exercises/{BENCH}"
        return (await apis[user_id].put(path, json={"exercise_id": None})).status_code

    async def disconnect(user_id: int) -> object:
        return (await apis[user_id].delete("/v1/me/hevy")).status_code

    async def match(user_id: int) -> object:
        return await match_activities(sessionmaker, user_id, [1], STRAVA_MATCH_WINDOW)

    async def routine_push(user_id: int) -> object:
        # One of the push's transactions (P9.17): the removal of rows outside the active program.
        return await push_write(sessionmaker, user_id, lambda rows: rows.remove_except([]))

    async def body_sync(user_id: int) -> object:
        weight = DayValue(MeasurementKind.WEIGHT, date(2026, 12, 1), Decimal("80.4"))
        return await store_body(sessionmaker, user_id, [weight], "none", NOW)

    return {
        "apply updated": (apply_new, AppliedEvent.UPDATED),
        "apply deleted": (apply_delete, AppliedEvent.DELETED),
        "re-projection": (reprojection, Reprojected(workouts=1, changed=0)),
        "template sync": (template_sync, (1, 1)),
        "re-link route": (relink, 200),
        "disconnect route": (disconnect, 202),
        "match job": (match, 0),
        "body sync": (body_sync, HevyDaysWritten(inserted=1, updated=0, unchanged=0, deleted=0)),
        "routine push": (routine_push, 0),
    }


async def _waiting(engine: AsyncEngine) -> list[tuple[int, str]]:
    """The backends of this database that wait for a lock: pid and statement."""
    async with engine.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT pid, query FROM pg_stat_activity "
                "WHERE wait_event_type = 'Lock' AND datname = current_database()"
            )
        )
        return [(pid, query) for pid, query in rows]


async def _waiting_or_done(
    engine: AsyncEngine, task: asyncio.Task[object]
) -> list[tuple[int, str]]:
    """Polls until a backend waits for a lock or the task has ended: a wait for a condition, with
    a bound only so that a hang fails."""
    for _ in range(1000):
        waiting = await _waiting(engine)
        if waiting or task.done():
            return waiting
        await asyncio.sleep(0.01)
    pytest.fail("the writer neither ended nor waited for a lock")


async def _held_besides_the_connection(engine: AsyncEngine, pid: int) -> list[str]:
    """The application's tables and indexes the backend holds a lock on, other than
    `hevy_connections` and its indexes."""
    async with engine.connect() as connection:
        rows = await connection.scalars(
            text(
                "SELECT DISTINCT c.relname FROM pg_locks l JOIN pg_class c ON c.oid = l.relation "
                "WHERE l.pid = :pid AND l.granted AND l.locktype = 'relation' "
                "AND c.relnamespace = 'public'::regnamespace "
                "AND c.oid <> 'hevy_connections'::regclass "
                "AND c.oid NOT IN (SELECT indexrelid FROM pg_index "
                "WHERE indrelid = 'hevy_connections'::regclass)"
            ),
            {"pid": pid},
        )
        return list(rows)


@pytest.mark.parametrize(
    "kind",
    [
        "apply updated",
        "apply deleted",
        "re-projection",
        "template sync",
        "re-link route",
        "disconnect route",
        "match job",
        "body sync",
        "routine push",
    ],
)
async def test_a_second_writer_of_the_user_waits_for_the_first_and_another_user_s_does_not(
    kind: str,
    engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    app: FastAPI,
    alice: Account,
    bob: Account,
) -> None:
    await _connected(sessionmaker, cipher, alice, KEY_1)
    await _connected(sessionmaker, cipher, bob, KEY_2)
    async with AsyncExitStack() as stack:
        apis = {
            user.id: await stack.enter_async_context(signed_in(app, user)) for user in (alice, bob)
        }
        write, answer = _writers(sessionmaker, apis)[kind]

        async with sessionmaker.begin() as session:  # the first writer of alice's, still open
            assert await HevyConnectionRepository(session, alice.id).lock_live()

            other = asyncio.create_task(write(bob.id))
            assert await _waiting_or_done(engine, other) == []
            assert await other == answer

            second = asyncio.create_task(write(alice.id))
            waiting = await _waiting_or_done(engine, second)
            assert not second.done()
            ((pid, statement),) = waiting
            assert "hevy_connections" in statement  # at the connection, first
            assert await _held_besides_the_connection(engine, pid) == []

        assert await second == answer


async def _run_worker(settings: Settings) -> HevyDeps:
    """A burst worker as production builds it: the registered functions and `startup`. No job try
    may fail (a failed try is a lost job, P9.14 part 6). The Hevy jobs' deps it built."""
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
    assert worker.jobs_failed == 0
    deps: HevyDeps = worker.ctx[HEVY_CTX_KEY]
    return deps


async def test_the_sync_s_apply_and_the_match_job_of_one_user_side_by_side(
    app: FastAPI,
    hevy_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
) -> None:
    """Linux only: arq's `Worker.close` sends SIGUSR1. A23: alice's incremental sync, whose apply
    links a new Hevy workout to its Strava twin, and `hevy_match_activities` for that twin (as
    `sync` queues it) run side by side in one burst worker. They take turns at her connection, no
    try fails, and the workout ends with the one link. `HEVY_STRAVA_MATCH_MINUTES` is 25 and the
    twin starts 22 minutes after the workout: the worker passes the setting. The connect's
    template sync and import of an empty history run first, so nothing is queued late."""
    start = datetime(2026, 11, 3, 7, 0, tzinfo=UTC)
    athlete = await create_athlete(sessionmaker, 9001, user_id=alice.id)
    async with sessionmaker.begin() as session:
        session.add(
            Activity(
                user_id=alice.id,
                strava_activity_id=940_001,
                athlete_id=athlete,
                name="Gym",
                sport_type="WeightTraining",
                start_date=start + timedelta(minutes=22),
                distance_m=0.0,
                moving_time_s=3000,
                elapsed_time_s=3000,
                elevation_gain_m=0.0,
                raw={"id": 940_001},
            )
        )
    async with signed_in(app, alice) as api:
        assert (await api.put("/v1/me/hevy", json={"api_key": KEY_1})).status_code == 201
    with run_fake_hevy(seed_workouts=0) as url:
        changes = {"hevy_api_base_url": url, "hevy_strava_match_minutes": 25}
        settings = hevy_settings.model_copy(update=changes)
        await _run_worker(settings)
        async with httpx.AsyncClient(base_url=url) as fake:
            body = {"action": "add", "id": W2, "start_time": start.isoformat()}
            added = await fake.post("/_control/workouts", json=body)
            assert added.status_code == 200, added.text
        pool = create_arq_redis(settings)
        try:
            assert await ArqJobQueue(pool).enqueue_hevy_sync(alice.id)
            assert await enqueue_hevy_activity_match(pool, alice.id, [940_001])
        finally:
            await pool.aclose()
        deps = await _run_worker(settings)

    async with sessionmaker() as session:
        links = await session.scalars(
            select(WorkoutRow.strava_activity_id).where(WorkoutRow.user_id == alice.id)
        )
        assert list(links) == [940_001]
    assert deps.strava_match == timedelta(minutes=25)


async def test_the_body_read_and_the_sync_s_apply_of_one_user_side_by_side(
    app: FastAPI,
    hevy_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
) -> None:
    """Linux only: arq's `Worker.close` sends SIGUSR1. P9.16, R4: alice's body read and her
    incremental sync, whose apply writes a new Hevy workout, run side by side in one burst worker.
    Both write rows under her version row of ADR 0038; they take turns at her connection, and no
    try fails. The connect's jobs run first, so nothing is queued late."""
    async with signed_in(app, alice) as api:
        assert (await api.put("/v1/me/hevy", json={"api_key": KEY_1})).status_code == 201
    with run_fake_hevy(seed_workouts=0) as url:
        settings = hevy_settings.model_copy(update={"hevy_api_base_url": url})
        await _run_worker(settings)
        async with httpx.AsyncClient(base_url=url) as fake:
            added = await fake.post("/_control/workouts", json={"action": "add", "id": W2})
            assert added.status_code == 200, added.text
            await change_body(fake, action="put", date="2031-01-05", weight_kg=79.6)
        pool = create_arq_redis(settings)
        try:
            assert await ArqJobQueue(pool).enqueue_hevy_sync(alice.id)
            body = await pool.enqueue_job(
                "hevy_sync_body", alice.id, _job_id=f"hevy-body:{alice.id}"
            )
            assert body is not None
        finally:
            await pool.aclose()
        await _run_worker(settings)

    async with sessionmaker() as session:
        workouts = await session.scalars(
            select(WorkoutRow.id).where(WorkoutRow.user_id == alice.id)
        )
        assert len(list(workouts)) == 1
    rows = await body_rows_of(sessionmaker, alice.id)
    # fake_hevy's 27 seeded entries, weight and body fat, and the weight put above.
    assert len(rows) == 55
    assert [(r["value"], r["source"]) for r in rows if r["measured_at"].year == 2031] == [
        (Decimal("79.60"), "hevy")
    ]


async def test_the_routine_push_and_the_sync_s_apply_of_one_user_side_by_side(
    app: FastAPI,
    hevy_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
) -> None:
    """Linux only: arq's `Worker.close` sends SIGUSR1. P9.17, R3: alice's routine push and her
    incremental sync, whose apply writes a new Hevy workout, run side by side in one burst worker.
    They take turns at her connection, and no try fails: the workout is stored and every day of
    her program has its routine. The connect's jobs run first, so nothing is queued late."""
    async with sessionmaker() as session:
        bench = await ExerciseRepository(session, OWNER_ID).by_slug("bench-press")
    assert bench is not None
    planned = {"exercise_id": bench.id, "sets": 3, "rep_min": 8, "rep_max": 12, "rest_seconds": 90}
    body = {
        "name": "Strength Block",
        "goal": "strength",
        "weeks": 8,
        "days": [{"name": name, "exercises": [planned]} for name in ("Upper A", "Upper B")],
    }
    async with signed_in(app, alice) as api:
        created = await api.post("/v1/training/programs", json=body)
        assert created.status_code == 201, created.text
        activated = await api.post(f"/v1/training/programs/{created.json()['id']}/activate")
        assert activated.status_code == 200, activated.text
        assert (await api.put("/v1/me/hevy", json={"api_key": KEY_1})).status_code == 201
    with run_fake_hevy(seed_workouts=0) as url:
        settings = hevy_settings.model_copy(update={"hevy_api_base_url": url})
        await _run_worker(settings)
        async with sessionmaker.begin() as session:
            await session.execute(
                update(HevyConnection)
                .where(HevyConnection.user_id == alice.id)
                .values(push_routines=True)
            )
        async with httpx.AsyncClient(base_url=url) as fake:
            added = await fake.post("/_control/workouts", json={"action": "add", "id": W2})
            assert added.status_code == 200, added.text
        pool = create_arq_redis(settings)
        try:
            queue = ArqJobQueue(pool)
            assert await queue.enqueue_hevy_sync(alice.id)
            assert await queue.enqueue_hevy_push_routines(alice.id)
        finally:
            await pool.aclose()
        await _run_worker(settings)

    async with sessionmaker() as session:
        workouts = await session.scalars(
            select(WorkoutRow.id).where(WorkoutRow.user_id == alice.id)
        )
        assert len(list(workouts)) == 1
        routines = await session.scalars(
            select(HevyRoutine.hevy_routine_id).where(HevyRoutine.user_id == alice.id)
        )
        found = list(routines)
    assert len(found) == 2
    assert None not in found
