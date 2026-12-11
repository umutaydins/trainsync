"""P9.14 spec item 6: `hevy_reproject` rebuilds a user's Hevy workouts from their raw copies
without a call to Hevy (ADR 0040, "Raw plus projection"): after a re-link only that template's
workouts, with `None` all of them; two runs at once, or one beside an apply of a newer copy, end
in the right rows (A7); it queues and sends nothing (A19, R6)."""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

import httpx
import pytest
import structlog
from arq.connections import ArqRedis
from arq.worker import Worker
from fastapi import FastAPI
from prometheus_client import REGISTRY
from redis.asyncio import Redis
from sqlalchemy import event, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.support.accounts import Account, signed_in
from tests.support.hevy import NOW
from tests.support.hevy_connections import KEY_1, KEY_2, connect_hevy, hevy_requests, queued
from tests.support.hevy_links import (
    builtin_id,
    exercises_of,
    job_ctx,
    link_template,
    links_of,
    own_exercise,
)
from tests.support.hevy_workouts import hevy_set, hevy_workout_with, rows_of
from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import ArqJobQueue, redis_settings
from trainsync.core.settings import Settings
from trainsync.entrypoints.worker.settings import WorkerSettings
from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.models import Workout
from trainsync.modules.hevy.apply import apply_updated, write_projection
from trainsync.modules.hevy.link_repository import HevyExerciseLinkRepository
from trainsync.modules.hevy.models import HevyWorkout, LinkOrigin
from trainsync.modules.hevy.projection import imported_workout
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.hevy.reproject import StoredWorkoutUnreadableError, reproject
from trainsync.modules.hevy.tasks import hevy_reproject
from trainsync.modules.hevy.workout_repository import HevyWorkoutRepository
from trainsync.modules.notifications.models import Notification
from trainsync.modules.training.client_ids import client_id
from trainsync.modules.training.repository import WorkoutRepository

BENCH = "79D0BB3A"  # the built-in bench press
CUSTOM = "900001"  # the user's own template, with an exercise the sync made
NEW = "C6272009"  # no link when the workouts were imported
WA = "0d3c2b1a-0000-4000-8000-0000000000a1"  # bench only
WB = "0d3c2b1a-0000-4000-8000-0000000000b2"  # the custom template, then bench


def _wa() -> Workout:
    return Workout.model_validate(
        hevy_workout_with(WA, [(BENCH, [hevy_set(0), hevy_set(1)])], title="Monday")
    )


def _wb(bench_weight: float = 60, updated_at: str = "2026-11-02T18:01:00Z") -> Workout:
    return Workout.model_validate(
        hevy_workout_with(
            WB,
            [
                (CUSTOM, [hevy_set(0, weight_kg=30), hevy_set(1, weight_kg=32.5)]),
                (BENCH, [hevy_set(0, weight_kg=bench_weight)]),
            ],
            title="Thursday",
            updated_at=updated_at,
        )
    )


async def _connected(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    account: Account,
    key: str,
) -> int:
    """The account connected, the bench linked to the built-in and the custom template to an
    exercise the sync made; returns the made exercise's id."""
    await connect_hevy(sessionmaker, cipher, account.id, hevy_user_id=f"hevy-{account.id}", key=key)
    bench = await builtin_id(sessionmaker, "bench-press")
    await link_template(
        sessionmaker, account.id, BENCH, origin=LinkOrigin.BUILTIN, exercise_id=bench
    )
    made = await own_exercise(sessionmaker, account.id, "hevy-900001", "Landmine Press")
    await link_template(
        sessionmaker,
        account.id,
        CUSTOM,
        origin=LinkOrigin.CREATED,
        exercise_id=made,
        title="Landmine Press",
        primary="shoulders",
    )
    return made


async def _relink(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, exercise_id: int
) -> None:
    async with sessionmaker.begin() as session:
        relinked = await HevyExerciseLinkRepository(session, user_id).relink(
            CUSTOM, exercise_id, NOW
        )
    assert relinked is not None


def _ctx(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    user: Account,
    **kwargs: Any,
) -> dict[str, Any]:
    return job_ctx(sessionmaker, cipher, hevy_client, f"hevy-reproject:{user.id}:*:1", **kwargs)


async def _exercises_by_set(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, hevy_workout_id: str
) -> dict[tuple[int, int], tuple[object, ...]]:
    """The sets of one Hevy workout by (exercise, set) position: exercise, index, weight."""
    sets = {row["client_id"]: row for row in (await rows_of(sessionmaker, user_id))["workout_sets"]}
    found: dict[tuple[int, int], tuple[object, ...]] = {}
    for exercise in range(3):
        for position in range(3):
            row = sets.get(client_id(f"hevy:{hevy_workout_id}:{exercise}:{position}"))
            if row is not None:
                found[exercise, position] = (row["exercise_id"], row["set_index"], row["weight_kg"])
    return found


def _sample(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


async def test_a_relink_moves_that_template_s_sets_and_leaves_the_rest(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
) -> None:
    await _connected(sessionmaker, cipher, alice, KEY_1)
    await _connected(sessionmaker, cipher, bob, KEY_2)
    for workout in (_wa(), _wb()):
        await apply_updated(sessionmaker, alice.id, workout, NOW)
    await apply_updated(sessionmaker, bob.id, _wb(), NOW)  # bob's copy uses the template too
    bench = await builtin_id(sessionmaker, "bench-press")
    squat = await builtin_id(sessionmaker, "back-squat")
    await _relink(sessionmaker, alice.id, squat)
    untouched = (await rows_of(sessionmaker, alice.id))["hevy_workouts"][0]  # WA's raw row
    bob_rows = await rows_of(sessionmaker, bob.id)
    reprojected = _sample("hevy_sync_total", kind="reproject", outcome="reprojected")
    changed = _sample("hevy_workouts_applied_total", event="reprojected")

    with structlog.testing.capture_logs() as entries:
        outcome = await hevy_reproject(
            _ctx(sessionmaker, cipher, hevy_client, alice), alice.id, CUSTOM
        )

    assert outcome == "reprojected"
    assert await _exercises_by_set(sessionmaker, alice.id, WB) == {
        (0, 0): (squat, 0, Decimal("30.00")),
        (0, 1): (squat, 1, Decimal("32.50")),
        (1, 0): (bench, 0, Decimal("60.00")),
    }
    after = await rows_of(sessionmaker, alice.id)
    assert after["hevy_workouts"][0] == untouched  # WA: no row written
    assert await rows_of(sessionmaker, bob.id) == bob_rows
    (line,) = [e for e in entries if e["event"] == "hevy_reprojected"]
    assert {k: v for k, v in line.items() if k != "event"} == {
        "log_level": "info",
        "user_id": alice.id,
        "hevy_template_id": CUSTOM,
        "workouts": 1,  # neither WA nor bob's copy
        "changed": 1,
    }
    assert not [e for e in entries if "Thursday" in repr(e) or "Monday" in repr(e)]
    assert _sample("hevy_sync_total", kind="reproject", outcome="reprojected") == reprojected + 1
    assert _sample("hevy_workouts_applied_total", event="reprojected") == changed + 1


async def test_none_reprojects_every_workout_and_makes_a_pending_exercise_once(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
) -> None:
    """Imported before the template had a link (`no_link`); a `pending` link now: one exercise
    is made, and both workouts' sets go on it."""
    await _connected(sessionmaker, cipher, alice, KEY_1)
    for workout_id in (WA, WB):
        workout = hevy_workout_with(workout_id, [(NEW, [hevy_set(0, weight_kg=100, reps=5)])])
        await apply_updated(sessionmaker, alice.id, Workout.model_validate(workout), NOW)
    await link_template(
        sessionmaker,
        alice.id,
        NEW,
        origin=LinkOrigin.PENDING,
        title="Deadlift (Trap Bar)",
        primary="glutes",
    )
    before = await exercises_of(sessionmaker, alice.id)

    with structlog.testing.capture_logs() as entries:
        outcome = await hevy_reproject(
            _ctx(sessionmaker, cipher, hevy_client, alice), alice.id, None
        )
    assert outcome == "reprojected"

    made = [e for e in await exercises_of(sessionmaker, alice.id) if e not in before]
    assert len(made) == 1
    link = (await links_of(sessionmaker, alice.id))[NEW]
    assert (link["origin"], link["exercise_id"]) == ("created", made[0]["id"])
    for workout_id in (WA, WB):
        assert await _exercises_by_set(sessionmaker, alice.id, workout_id) == {
            (0, 0): (made[0]["id"], 0, Decimal("100.00"))
        }
    raws = (await rows_of(sessionmaker, alice.id))["hevy_workouts"]
    assert [(r["projected_sets"], r["skipped"]) for r in raws] == [(1, {}), (1, {})]
    (line,) = [e for e in entries if e["event"] == "hevy_reprojected"]
    assert (line["hevy_template_id"], line["workouts"], line["changed"]) == (None, 2, 2)


async def test_two_reprojections_at_once_end_in_the_rows_of_one(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
) -> None:
    await _connected(sessionmaker, cipher, alice, KEY_1)
    for workout in (_wa(), _wb()):
        await apply_updated(sessionmaker, alice.id, workout, NOW)
    squat = await builtin_id(sessionmaker, "back-squat")
    await _relink(sessionmaker, alice.id, squat)
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice)

    outcomes = await asyncio.gather(
        hevy_reproject(ctx, alice.id, None), hevy_reproject(ctx, alice.id, CUSTOM)
    )

    assert outcomes == ["reprojected", "reprojected"]
    assert await _exercises_by_set(sessionmaker, alice.id, WB) == {
        (0, 0): (squat, 0, Decimal("30.00")),
        (0, 1): (squat, 1, Decimal("32.50")),
        (1, 0): (await builtin_id(sessionmaker, "bench-press"), 0, Decimal("60.00")),
    }
    rows = await rows_of(sessionmaker, alice.id)
    with structlog.testing.capture_logs() as entries:
        await hevy_reproject(ctx, alice.id, None)
    assert await rows_of(sessionmaker, alice.id) == rows
    (line,) = [e for e in entries if e["event"] == "hevy_reprojected"]
    assert (line["workouts"], line["changed"]) == (2, 0)


async def _lock_waits(engine: AsyncEngine) -> int:
    """Backends of this database waiting for a lock."""
    async with engine.connect() as connection:
        waiting = await connection.scalar(
            text(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE wait_event_type = 'Lock' AND datname = current_database()"
            )
        )
    return int(waiting or 0)


async def test_a_reprojection_beside_an_apply_of_a_newer_copy_ends_in_the_newer_one(
    engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
) -> None:
    """The apply holds the connection and the workout; the re-projection waits for it (A39) and
    then reads the raw copy the apply wrote (A7), so it does not write the older one back."""
    await _connected(sessionmaker, cipher, alice, KEY_1)
    await apply_updated(sessionmaker, alice.id, _wb(), NOW)
    newer = _wb(bench_weight=70, updated_at="2026-11-03T08:00:00Z")
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice)

    async with sessionmaker.begin() as session:  # the apply of the newer copy, not committed
        assert await HevyConnectionRepository(session, alice.id).lock_live()
        held, _ = await WorkoutRepository(session, alice.id).lock_imported(imported_workout(newer))
        await write_projection(session, alice.id, held.id, newer, newer.raw(), NOW)
        running = asyncio.create_task(hevy_reproject(ctx, alice.id, None))
        for _ in range(1000):  # until the re-projection waits for a lock
            if await _lock_waits(engine):
                break
            await asyncio.sleep(0.01)
        else:
            running.cancel()
            pytest.fail("the re-projection never waited for the apply")

    assert await running == "reprojected"
    (raw,) = (await rows_of(sessionmaker, alice.id))["hevy_workouts"]
    assert raw["raw"] == newer.raw()
    sets = await _exercises_by_set(sessionmaker, alice.id, WB)
    assert sets[1, 0][2] == Decimal("70.00")


@contextmanager
def _statements(engine: AsyncEngine) -> Iterator[list[str]]:
    seen: list[str] = []

    def record(*args: Any) -> None:
        seen.append(args[2])  # (connection, cursor, statement, parameters, context, many)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


def _first(seen: list[str], *parts: str) -> int:
    return next(i for i, statement in enumerate(seen) if all(p in statement for p in parts))


async def test_the_connection_is_locked_first_and_the_raw_copy_read_last(
    engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
) -> None:
    """A7 and A39: the connection (`FOR NO KEY UPDATE`), then the workout (`FOR UPDATE`), then
    the raw copy."""
    await _connected(sessionmaker, cipher, alice, KEY_1)
    await apply_updated(sessionmaker, alice.id, _wb(), NOW)
    with _statements(engine) as seen:
        await hevy_reproject(_ctx(sessionmaker, cipher, hevy_client, alice), alice.id, None)
    connection = _first(seen, "FROM hevy_connections", "FOR NO KEY UPDATE")
    held = _first(seen, "FROM workouts", "FOR UPDATE")
    assert connection < held < _first(seen, "SELECT hevy_workouts.raw")


async def test_it_calls_nothing_queues_nothing_and_sends_nothing(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy_client: httpx.AsyncClient,
    integration_settings: Settings,
    redis: Redis,
    alice: Account,
) -> None:
    """R6 and A19, with a real queue: no Hevy request, no job, no message."""
    await _connected(sessionmaker, cipher, alice, KEY_1)
    for workout in (_wa(), _wb()):
        await apply_updated(sessionmaker, alice.id, workout, NOW)
    await _relink(sessionmaker, alice.id, await builtin_id(sessionmaker, "back-squat"))
    pool = ArqRedis.from_url(integration_settings.redis_url)
    try:
        ctx = _ctx(sessionmaker, cipher, hevy_client, alice, queue=ArqJobQueue(pool))
        assert await hevy_reproject(ctx, alice.id, None) == "reprojected"
    finally:
        await pool.aclose()

    assert await hevy_requests(fake_hevy_client) == 0
    assert await redis.keys("arq:*") == []
    async with sessionmaker() as session:
        assert await session.scalar(select(func.count()).select_from(Notification)) == 0


async def test_a_connection_being_removed_stops_it(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
) -> None:
    await _connected(sessionmaker, cipher, alice, KEY_1)
    await apply_updated(sessionmaker, alice.id, _wb(), NOW)
    await _relink(sessionmaker, alice.id, await builtin_id(sessionmaker, "back-squat"))
    async with sessionmaker.begin() as session:
        assert await HevyConnectionRepository(session, alice.id).start_disconnect()
    rows = await rows_of(sessionmaker, alice.id)
    skipped = _sample("hevy_sync_total", kind="reproject", outcome="skipped")

    with structlog.testing.capture_logs() as entries:
        outcome = await hevy_reproject(
            _ctx(sessionmaker, cipher, hevy_client, alice), alice.id, None
        )

    assert outcome == "skipped"
    assert await rows_of(sessionmaker, alice.id) == rows
    (line,) = [e for e in entries if e["event"] == "hevy_workouts_paused"]
    assert (line["log_level"], line["user_id"], line["kind"]) == ("info", alice.id, "reproject")
    assert _sample("hevy_sync_total", kind="reproject", outcome="skipped") == skipped + 1


async def test_the_lists_are_the_caller_s(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    """ADR 0035: `for_reprojection` and `has_repairable_skips` read only the caller's rows."""
    await _connected(sessionmaker, cipher, alice, KEY_1)
    await _connected(sessionmaker, cipher, bob, KEY_2)
    await apply_updated(sessionmaker, alice.id, _wb(), NOW)
    workout = Workout.model_validate(hevy_workout_with(WA, [(NEW, [hevy_set(0)])]))
    await apply_updated(sessionmaker, bob.id, workout, NOW)
    await link_template(sessionmaker, bob.id, NEW, origin=LinkOrigin.PENDING, primary="glutes")

    async with sessionmaker() as session:
        alice_raws = HevyWorkoutRepository(session, alice.id)
        bob_raws = HevyWorkoutRepository(session, bob.id)
        assert [hevy_id for hevy_id, _ in await alice_raws.for_reprojection(None)] == [WB]
        assert [hevy_id for hevy_id, _ in await alice_raws.for_reprojection(NEW)] == []
        assert [hevy_id for hevy_id, _ in await bob_raws.for_reprojection(NEW)] == [WA]
        assert await bob_raws.has_repairable_skips() is True
        assert await alice_raws.has_repairable_skips() is False


async def _run_worker(settings: Settings) -> None:
    """A burst worker as production builds it: the registered functions and `startup`. No job try
    may fail: arq tries a job that raised again only after a `Retry`, so a failed try is a lost
    job (P9.14 part 6)."""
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


async def test_the_worker_runs_the_reprojection_a_relink_queued(
    app: FastAPI,
    hevy_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    """Linux only: arq's `Worker.close` sends SIGUSR1. Hevy's address is `.invalid`: the job
    calls nothing."""
    await _connected(sessionmaker, cipher, alice, KEY_1)
    await apply_updated(sessionmaker, alice.id, _wb(), NOW)
    squat = await builtin_id(sessionmaker, "back-squat")
    async with signed_in(app, alice) as api:
        relinked = await api.put(f"/v1/me/hevy/exercises/{CUSTOM}", json={"exercise_id": squat})
        assert relinked.status_code == 200, relinked.text

    await _run_worker(hevy_settings)

    sets = await _exercises_by_set(sessionmaker, alice.id, WB)
    assert [sets[0, 0][0], sets[0, 1][0]] == [squat, squat]
    assert await queued(app) == []


async def test_an_unreadable_stored_copy_raises_without_its_values(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    """P9.14 QA finding 1 (A16 of P9.15): a stored copy the model no longer reads stops the
    re-projection with an error that says where it differs, as the client's does, and no value
    of it. Its text, its repr and pytest's report of it, with the arguments of every frame, hold
    neither the title nor the note, and it chains no cause: arq's error line of the job shows
    what this report shows."""
    await _connected(sessionmaker, cipher, alice, KEY_1)
    await apply_updated(sessionmaker, alice.id, _wa(), NOW)
    # Built at run time: pytest's report shows the test's own source, which must not hold them.
    words = (f"Canary title of user {alice.id}", f"Canary note of user {alice.id}")
    broken = {**_wa().raw(), "title": words[0], "description": words[1], "exercises": words[1]}
    async with sessionmaker.begin() as session:
        await session.execute(
            update(HevyWorkout).where(HevyWorkout.user_id == alice.id).values(raw=broken)
        )

    with pytest.raises(StoredWorkoutUnreadableError) as raised:
        await reproject(sessionmaker, alice.id, None, NOW)

    error = raised.value
    report = str(raised.getrepr(funcargs=True, showlocals=False, chain=True))
    for shown in (str(error), repr(error), report):
        assert not [word for word in words if word in shown], shown
    assert str(error) == f"hevy workout {WA}: exercises list_type"
    assert error.__cause__ is None
    assert error.__suppress_context__ is True
