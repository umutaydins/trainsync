"""A39 of the P9.14 brief: one user's Hevy writers take turns. Every transaction that writes a
user's links, Hevy workouts, their sets or an exercise made for a link takes the user's connection
first and exclusively (`lock_live`) and holds it until it ends: the apply, the re-projection, the
template sync's write and the re-link route. A second writer of that user waits at the connection,
before it holds any other row, and goes on when the first ends; a writer of another user does not
wait. A disconnect waits for a writer too.

Two writers of one user that ran side by side deadlocked: the import's apply held the user's
`user_data_versions` row (bumped by a trigger of migration 0018) and waited for the exercise a
re-projection was making for a `pending` link, which waited for that version row
(`docs/log/P9.14.md`, part 6)."""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.support.accounts import Account, signed_in
from tests.support.hevy import NOW
from tests.support.hevy_connections import KEY_1, KEY_2, connect_hevy
from tests.support.hevy_links import builtin_id, link_template
from tests.support.hevy_workouts import hevy_set, hevy_workout_with
from trainsync.core.crypto import TokenCipher
from trainsync.integrations.hevy.models import ExerciseTemplate, Workout
from trainsync.modules.hevy.apply import AppliedEvent, apply_deleted, apply_updated
from trainsync.modules.hevy.models import LinkOrigin
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.hevy.reproject import Reprojected, reproject
from trainsync.modules.hevy.templates import store_templates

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

    return {
        "apply updated": (apply_new, AppliedEvent.UPDATED),
        "apply deleted": (apply_delete, AppliedEvent.DELETED),
        "re-projection": (reprojection, Reprojected(workouts=1, changed=0)),
        "template sync": (template_sync, (1, 1)),
        "re-link route": (relink, 200),
        "disconnect route": (disconnect, 202),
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
