"""The routine push's triggers from Hevy and its back-link (P9.17 spec items 6 and 8, plan part 4;
ADR 0040, "Routine push").

A Hevy workout whose `routine_id` is a routine of the user's mapping is projected with that day and
the program version the routine was pushed with, once: a later apply never moves it. Workouts
imported before the push named a routine get their day after it. Since a Hevy workout can now have
a day, every transaction that writes a user's Hevy workouts takes the user's program rows `FOR KEY
SHARE` between the connection and the first workout row (A7, Q12): beside an edit that removes the
day, a writer of a workout of that day deadlocked on the user's version row of ADR 0038.

alice is on fake account 1 and bob on fake account 2; the push job's clock is the fake's."""

import asyncio
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import timedelta
from typing import Any

import httpx
import pytest
from arq import Retry
from fastapi import FastAPI
from sqlalchemy import event, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from fake_hevy.seed import FakeExercise, FakeSet, FakeWorkout, template
from fake_hevy.state import FakeHevyState
from fake_strava.clock import FakeClock
from tests.support.accounts import Account, signed_in
from tests.support.hevy import NOW
from tests.support.hevy_connections import KEY_1, KEY_2
from tests.support.hevy_links import NoQueue, job_ctx, link_template
from tests.support.hevy_routines import (
    PROGRAMS,
    active_program,
    connect_pushing,
    exercise_ids,
    fake_requests,
    ours,
    program_body,
    program_of,
    requests_between,
    routine_rows,
)
from tests.support.hevy_workouts import hevy_workout_json, store_hevy_workout
from trainsync.core.crypto import TokenCipher
from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.models import Workout
from trainsync.modules.hevy import reproject as reproject_module
from trainsync.modules.hevy.apply import (
    AppliedEvent,
    apply_deleted,
    apply_updated,
    write_projection,
)
from trainsync.modules.hevy.match import STRAVA_MATCH_WINDOW, match_activities
from trainsync.modules.hevy.models import HevyConnection, HevyRoutine, LinkOrigin
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.hevy.reproject import Reprojected, reproject
from trainsync.modules.hevy.routine_repository import HevyRoutineRepository
from trainsync.modules.hevy.tasks import HEVY_CTX_KEY, hevy_push_routines, hevy_sync
from trainsync.modules.hevy.webhook import handle_webhook_event
from trainsync.modules.training.models import ChangeSource, ProgramVersion
from trainsync.modules.training.models import Workout as WorkoutRow
from trainsync.modules.training.program_snapshot import ProgramSnapshot
from trainsync.modules.training.repository import ProgramRepository

BENCH = "79D0BB3A"
SQUAT = "D04AC939"
W1 = "0d3c2b1a-0000-4000-8000-0000000000c1"  # Hevy workouts of the tests
W2 = "0d3c2b1a-0000-4000-8000-0000000000c2"
ROUTINE = "routine-of-day-2"  # a routine id the mapping holds for the second day
TWO_DAYS = [("Upper A", ["bench-press"]), ("Lower A", ["back-squat"])]

Run = Callable[[], Awaitable[str]]


@pytest.fixture
def push(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_clock: FakeClock,
) -> Callable[[int], Run]:
    """The push job of a user, as the worker runs it, on the fake's clock."""

    def of(user_id: int) -> Run:
        ctx = job_ctx(
            sessionmaker, cipher, hevy_client, f"hevy-push:{user_id}", clock=fake_clock.now
        )
        return lambda: hevy_push_routines(ctx, user_id)

    return of


class _Queue(NoQueue):
    """What a Hevy job of these tests may queue: the push, a summary and the template sync;
    recorded. Any other job fails the test."""

    def __init__(self) -> None:
        self.pushes: list[int] = []

    async def enqueue_hevy_push_routines(self, user_id: int) -> bool:
        self.pushes.append(user_id)
        return True

    async def enqueue_hevy_summary(self, workout_id: int) -> bool:
        return True

    async def enqueue_hevy_sync_templates(
        self, user_id: int, *, defer: timedelta | None = None
    ) -> bool:
        return True


def _ctx(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_clock: FakeClock,
    queue: _Queue,
) -> dict[str, Any]:
    return job_ctx(sessionmaker, cipher, hevy_client, "job", queue=queue, clock=fake_clock.now)


async def _imports_finished(
    sessionmaker: async_sessionmaker[AsyncSession], fake_hevy: FakeHevyState, fake_clock: FakeClock
) -> None:
    """Every connection's first import finished an hour ago, and no workout at the fake: the
    incremental sync reads only what a test adds."""
    for number in (1, 2):
        fake_hevy.account_number(number).workouts = {}
        fake_hevy.account_number(number).deleted.clear()
    started = fake_clock.now() - timedelta(hours=1)
    async with sessionmaker.begin() as session:
        await session.execute(
            update(HevyConnection).values(
                backfill_started_at=started, backfill_finished_at=started, events_since=started
            )
        )


async def _add_from_routine(
    fake_hevy_client: httpx.AsyncClient, account: int, workout_id: str, routine_id: str | None
) -> None:
    """The user starts a workout from this routine in the Hevy app and saves it."""
    body = {"action": "add", "account": account, "id": workout_id, "routine_id": routine_id}
    added = await fake_hevy_client.post("/_control/workouts", json=body)
    assert added.status_code == 200, added.text


async def _workout(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int
) -> tuple[int | None, int | None]:
    """(day, version row) of the user's one workout."""
    async with sessionmaker() as session:
        (row,) = (
            await session.execute(
                select(WorkoutRow.program_day_id, WorkoutRow.program_version_id).where(
                    WorkoutRow.user_id == user_id
                )
            )
        ).all()
    return row.program_day_id, row.program_version_id


async def _version_row(
    sessionmaker: async_sessionmaker[AsyncSession], program_id: int, number: int
) -> int:
    async with sessionmaker() as session:
        found = await session.scalar(
            select(ProgramVersion.id).where(
                ProgramVersion.program_id == program_id, ProgramVersion.version == number
            )
        )
    assert found is not None
    return int(found)


# ------------------------------------------------------------------------- acceptance rows


def _heavy_bench(workout_id: str, fake_clock: FakeClock) -> FakeWorkout:
    """3 sets of 12 at 60 kg on the bench: every set at the top of 8 to 12."""
    end = fake_clock.now() - timedelta(minutes=30)
    saved = end + timedelta(minutes=1)
    sets = [FakeSet(i, "normal", 60, 12) for i in range(3)]
    return FakeWorkout(
        id=workout_id,
        title="Push",
        start_time=end - timedelta(hours=1),
        end_time=end,
        created_at=saved,
        updated_at=saved,
        exercises=[FakeExercise(0, template(BENCH), sets)],
    )


async def test_an_imported_workout_that_raises_a_suggestion_updates_only_its_day(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    fake_clock: FakeClock,
    push: Callable[[int], Run],
    alice: Account,
    bob: Account,
) -> None:
    """Acceptance row 3: after the push, a Hevy workout of 3 x 12 at 60 kg on the bench (day 1's
    exercise; day 2 has the squat) comes by the webhook and queues alice's push; the run sends one
    `PUT`, day 1's, with 62.5 kg in every set; day 2's routine stays as it was, and so do bob's."""
    bench = (await exercise_ids(sessionmaker))["bench-press"]
    for user, key in ((alice, KEY_1), (bob, KEY_2)):
        await connect_pushing(sessionmaker, cipher, user, key)
        await link_template(
            sessionmaker, user.id, BENCH, origin=LinkOrigin.BUILTIN, exercise_id=bench
        )
        async with signed_in(app, user) as api:
            await active_program(api, sessionmaker, TWO_DAYS)
        assert await push(user.id)() == "pushed"
    rows = await routine_rows(sessionmaker, alice.id)
    routines = fake_hevy.account_number(1).routines
    lower = list(routines[rows[1].hevy_routine_id or ""].exercises)
    bobs = {r.id: list(r.exercises) for r in ours(fake_hevy.account_number(2))[1]}
    fake_hevy.account_number(1).workouts[W1] = _heavy_bench(W1, fake_clock)
    queue = _Queue()
    deps = _ctx(sessionmaker, cipher, hevy_client, fake_clock, queue)[HEVY_CTX_KEY]
    payload = {"user_id": alice.id, "workout_id": W1}

    assert await handle_webhook_event(deps, payload, fake_clock.now()) == ("applied", None)
    assert queue.pushes == [alice.id]
    before = await fake_requests(fake_hevy_client)
    assert await push(alice.id)() == "pushed"

    assert requests_between(before, await fake_requests(fake_hevy_client)) == {
        "PUT /v1/routines/{routine_id}": {"200": 1}
    }
    upper = routines[rows[0].hevy_routine_id or ""].exercises
    assert [s["weight_kg"] for s in upper[0]["sets"]] == [62.5, 62.5, 62.5]
    assert routines[rows[1].hevy_routine_id or ""].exercises == lower
    assert {r.id: list(r.exercises) for r in ours(fake_hevy.account_number(2))[1]} == bobs


async def test_a_workout_from_a_pushed_routine_has_its_day_and_the_rotation_moves_on(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    fake_clock: FakeClock,
    push: Callable[[int], Run],
    alice: Account,
    bob: Account,
) -> None:
    """Acceptance row 5: alice logs a workout in Hevy from day 1's routine; the incremental sync
    gives it day 1 and the version row the routine was pushed with, and the next day is day 2.
    bob's workout that names alice's routine id gets no day: the mapping read is alice's alone."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    await connect_pushing(sessionmaker, cipher, bob, KEY_2)
    async with signed_in(app, alice) as api:
        day_ids = await active_program(api, sessionmaker, TWO_DAYS)
        assert await push(alice.id)() == "pushed"
        await _imports_finished(sessionmaker, fake_hevy, fake_clock)
        upper = (await routine_rows(sessionmaker, alice.id))[0].hevy_routine_id
        await _add_from_routine(fake_hevy_client, 1, W1, upper)
        await _add_from_routine(fake_hevy_client, 2, W2, upper)
        queue = _Queue()
        ctx = _ctx(sessionmaker, cipher, hevy_client, fake_clock, queue)
        for user in (alice, bob):
            assert await hevy_sync(ctx, user.id) == "synced"

        program_id = await program_of(sessionmaker, day_ids[0])
        assert await _workout(sessionmaker, alice.id) == (
            day_ids[0],
            await _version_row(sessionmaker, program_id, 1),
        )
        next_day = await api.get(f"{PROGRAMS}/active/next-day")
        assert next_day.status_code == 200, next_day.text
        assert next_day.json()["day_id"] == day_ids[1]
    assert await _workout(sessionmaker, bob.id) == (None, None)


# ------------------------------------------------------------------------------- the back-link


async def test_a_linked_day_is_never_moved(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    fake_clock: FakeClock,
    push: Callable[[int], Run],
    alice: Account,
    bob: Account,
) -> None:
    """A workout keeps the day and the version it was linked with: after a new version is pushed
    and the workout is edited in Hevy and applied again, as an app workout keeps its first day
    and version (ADR 0043). bob's own workout from his routine is linked to his day."""
    ids = await exercise_ids(sessionmaker)
    days: dict[int, list[int]] = {}
    for user, key in ((alice, KEY_1), (bob, KEY_2)):
        await connect_pushing(sessionmaker, cipher, user, key)
        async with signed_in(app, user) as api:
            days[user.id] = await active_program(api, sessionmaker, TWO_DAYS)
        assert await push(user.id)() == "pushed"
    await _imports_finished(sessionmaker, fake_hevy, fake_clock)
    for number, user, workout_id in ((1, alice, W1), (2, bob, W2)):
        routine = (await routine_rows(sessionmaker, user.id))[0].hevy_routine_id
        await _add_from_routine(fake_hevy_client, number, workout_id, routine)
    queue = _Queue()
    ctx = _ctx(sessionmaker, cipher, hevy_client, fake_clock, queue)
    for user in (alice, bob):
        assert await hevy_sync(ctx, user.id) == "synced"
    program_id = await program_of(sessionmaker, days[alice.id][0])
    linked = (days[alice.id][0], await _version_row(sessionmaker, program_id, 1))
    assert await _workout(sessionmaker, alice.id) == linked

    changed = [("Upper A", ["bench-press", "back-squat"]), TWO_DAYS[1]]
    async with signed_in(app, alice) as api:
        edited = await api.put(f"{PROGRAMS}/{program_id}", json=program_body(ids, changed))
        assert edited.status_code == 200, edited.text
    assert await push(alice.id)() == "pushed"
    assert {r.program_version for r in await routine_rows(sessionmaker, alice.id)} == {2}
    fake_clock.advance(timedelta(minutes=5))
    body = {"action": "edit", "account": 1, "id": W1, "title": "Push, edited"}
    assert (await fake_hevy_client.post("/_control/workouts", json=body)).status_code == 200
    assert await hevy_sync(ctx, alice.id) == "synced"

    assert await _workout(sessionmaker, alice.id) == linked
    bobs = await _workout(sessionmaker, bob.id)
    assert bobs[0] == days[bob.id][0]


def _kill_store_created(monkeypatch: pytest.MonkeyPatch) -> None:
    """The worker stops right after Hevy made a routine, before its id is stored."""

    async def killed(*_: Any, **__: Any) -> None:
        raise _Killed

    monkeypatch.setattr(HevyRoutineRepository, "store_created", killed)


class _Killed(BaseException):
    """The worker stopped between Hevy's answer and the write of its result."""


async def test_a_workout_imported_before_the_push_gets_its_day_after_it(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    fake_clock: FakeClock,
    push: Callable[[int], Run],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
    bob: Account,
) -> None:
    """Plan section 3, step 7: day 1's routine was made at Hevy but its id not stored (the worker
    stopped); alice logs a workout from it, which the sync imports without a day. The next run
    takes the routine from Hevy's list and re-projects the workouts that name it: the workout gets
    day 1. The run's own change of a workout moves her data version, so the job runs once more,
    and that run changes nothing. bob's workout of the same routine id stays without a day."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    await connect_pushing(sessionmaker, cipher, bob, KEY_2)
    async with signed_in(app, alice) as api:
        day_ids = await active_program(api, sessionmaker, TWO_DAYS)
    await _imports_finished(sessionmaker, fake_hevy, fake_clock)
    _kill_store_created(monkeypatch)
    with pytest.raises(_Killed):
        await push(alice.id)()
    monkeypatch.undo()
    (made,) = ours(fake_hevy.account_number(1))[1]  # day 1's, made at Hevy
    assert [r.hevy_routine_id for r in await routine_rows(sessionmaker, alice.id)] == [None, None]
    await _add_from_routine(fake_hevy_client, 1, W1, made.id)
    await _add_from_routine(fake_hevy_client, 2, W2, made.id)
    queue = _Queue()
    ctx = _ctx(sessionmaker, cipher, hevy_client, fake_clock, queue)
    for user in (alice, bob):
        assert await hevy_sync(ctx, user.id) == "synced"
    assert await _workout(sessionmaker, alice.id) == (None, None)

    try:
        outcome = await push(alice.id)()
    except Retry:
        outcome = "rerun"

    program_id = await program_of(sessionmaker, day_ids[0])
    assert await _workout(sessionmaker, alice.id) == (
        day_ids[0],
        await _version_row(sessionmaker, program_id, 1),
    )
    assert outcome == "rerun"
    assert await push(alice.id)() == "unchanged"
    assert await _workout(sessionmaker, bob.id) == (None, None)


# ---------------------------------------------------------------------------- lock order


@contextmanager
def _transactions(engine: AsyncEngine) -> Iterator[list[list[tuple[str, Any]]]]:
    """The statements of each transaction, with their parameters, in the order they were sent
    (one test, one connection at a time)."""
    found: list[list[tuple[str, Any]]] = []

    def begin(*_: Any) -> None:
        found.append([])

    def record(*args: Any) -> None:
        if not found:
            found.append([])
        found[-1].append((args[2], args[3]))  # (connection, cursor, statement, parameters, ...)

    event.listen(engine.sync_engine, "begin", begin)
    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield found
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
        event.remove(engine.sync_engine, "begin", begin)


WORKOUTS = re.compile(r"\bworkouts\b")  # not `hevy_workouts`, not `workout_sets`


def _first(statements: list[tuple[str, Any]], found: Callable[[str], bool]) -> int:
    return next((i for i, (s, _) in enumerate(statements) if found(s)), len(statements))


def _programs_held(statement: str) -> bool:
    return "FROM programs" in statement and "FOR KEY SHARE" in statement


WRITERS = ["apply", "delete", "reproject", "match", "disconnect", "push rows"]


@pytest.mark.parametrize("writer", WRITERS)
async def test_every_writer_of_hevy_workouts_holds_the_user_s_programs_before_a_workout(
    writer: str,
    engine: AsyncEngine,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    push: Callable[[int], Run],
    alice: Account,
    bob: Account,
) -> None:
    """A7 (Q12): in the transaction that writes, alice's connection comes first, then her program
    rows `FOR KEY SHARE` (hers alone), then the first statement on `workouts`; for the push, the
    insert of its mapping rows, which name a day. The disconnect holds the programs before its
    delete of the connection."""
    bench = (await exercise_ids(sessionmaker))["bench-press"]
    for user, key in ((alice, KEY_1), (bob, KEY_2)):
        await connect_pushing(sessionmaker, cipher, user, key)
        await link_template(
            sessionmaker, user.id, BENCH, origin=LinkOrigin.BUILTIN, exercise_id=bench
        )
        async with signed_in(app, user) as api:
            await active_program(api, sessionmaker, TWO_DAYS)
    first = Workout.model_validate(hevy_workout_json(W1))
    assert (await apply_updated(sessionmaker, alice.id, first, NOW)).event is AppliedEvent.UPDATED
    if writer == "disconnect":
        async with sessionmaker.begin() as session:
            assert await HevyConnectionRepository(session, alice.id).start_disconnect()
    target: Callable[[str], bool] = (
        (lambda s: s.lstrip().startswith("INSERT INTO hevy_routines"))
        if writer == "push rows"
        else (lambda s: WORKOUTS.search(s) is not None)
    )

    with _transactions(engine) as transactions:
        await _write_as(writer, sessionmaker, push, alice.id)

    (statements,) = [t for t in transactions if any(target(s) for s, _ in t)]
    connection = _first(statements, lambda s: "hevy_connections" in s)
    programs = _first(statements, _programs_held)
    workout = _first(statements, target)
    assert connection < programs < workout, statements
    assert alice.id in tuple(statements[programs][1])
    assert bob.id not in tuple(statements[programs][1])
    if writer == "disconnect":
        # Its delete reaches the mapping rows by cascade, as an edit's delete of a day does: the
        # programs are held before (a lock of the connection comes first).
        deleted = _first(
            statements, lambda s: s.lstrip().startswith("DELETE FROM hevy_connections")
        )
        assert connection < programs < deleted < workout, statements


async def _write_as(
    writer: str,
    sessionmaker: async_sessionmaker[AsyncSession],
    push: Callable[[int], Run],
    user_id: int,
) -> None:
    if writer == "apply":
        second = Workout.model_validate(hevy_workout_json(W2))
        assert (await apply_updated(sessionmaker, user_id, second, NOW)).event is not None
    elif writer == "delete":
        assert (await apply_deleted(sessionmaker, user_id, W1, None)).event is not None
    elif writer == "reproject":
        assert await reproject(sessionmaker, user_id, None, NOW) is not None
    elif writer == "match":
        assert await match_activities(sessionmaker, user_id, [1], STRAVA_MATCH_WINDOW) == 0
    elif writer == "disconnect":
        async with sessionmaker.begin() as session:
            assert await HevyConnectionRepository(session, user_id).finish_disconnect()
    else:
        assert await push(user_id)() == "pushed"


# ---------------------------------------------------------------------- the deadlock of Q12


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


async def _waiting_or_done(engine: AsyncEngine, task: asyncio.Task[Any]) -> list[tuple[int, str]]:
    """Polls until a backend waits for a lock or the task has ended: a wait for a condition, with
    a bound only so that a hang fails."""
    for _ in range(1000):
        waiting = await _waiting(engine)
        if waiting or task.done():
            return waiting
        await asyncio.sleep(0.01)
    pytest.fail("the writer neither ended nor waited for a lock")


Start = Callable[[Coroutine[Any, Any, Any]], asyncio.Task[Any]]


@asynccontextmanager
async def _side_by_side() -> AsyncIterator[Start]:
    """Starts writers beside the test's open transaction. Put it before that transaction in the
    `async with`: on leaving, after the transaction has ended, it waits for every writer, so a
    test that fails while one waits leaves no transaction open for the next test's cleanup to
    wait on."""
    tasks: list[asyncio.Task[Any]] = []

    def start(writer: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        tasks.append(asyncio.create_task(writer))
        return tasks[-1]

    try:
        yield start
    finally:
        await asyncio.gather(*tasks, return_exceptions=True)


async def _without_the_last_day(
    session: AsyncSession, user_id: int, program_id: int
) -> ProgramSnapshot:
    version = await ProgramRepository(session, user_id).version(program_id, 1)
    assert version is not None
    content = ProgramSnapshot.model_validate(version.snapshot)
    return content.model_copy(update={"days": content.days[:1]})


async def _remove_the_last_day(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, program_id: int
) -> None:
    async with sessionmaker.begin() as session:
        content = await _without_the_last_day(session, user_id, program_id)
        written = await ProgramRepository(session, user_id).change(
            program_id, content, source=ChangeSource.USER
        )
        assert written is not None
        assert written.created


@pytest.mark.parametrize("order", ["edit first", "re-projection first"])
async def test_a_reprojection_beside_an_edit_that_removes_the_day_does_not_deadlock(
    order: str,
    engine: AsyncEngine,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
) -> None:
    """Q12 on the real schema: alice's edit removes day 2 (the program `FOR UPDATE`, a write that
    takes her version row, the day's delete whose `SET NULL` needs the workout's row) beside a
    re-projection of a workout that names day 2's routine (the workout, then writes that need the
    version row). The re-projection waits at her programs, or the edit waits at its program, in
    either order of start; both commit, and the workout ends without a day."""
    bench = (await exercise_ids(sessionmaker))["bench-press"]
    await connect_pushing(sessionmaker, cipher, alice, KEY_1, push=False)
    await link_template(sessionmaker, alice.id, BENCH, origin=LinkOrigin.BUILTIN, exercise_id=bench)
    async with signed_in(app, alice) as api:
        day_ids = await active_program(api, sessionmaker, TWO_DAYS)
    program_id = await program_of(sessionmaker, day_ids[0])
    async with sessionmaker.begin() as session:
        session.add(
            HevyRoutine(
                user_id=alice.id,
                program_day_id=day_ids[1],
                hevy_routine_id=ROUTINE,
                program_version=1,
            )
        )
    raw = hevy_workout_json(W1)
    raw["routine_id"] = ROUTINE
    # Imported before the routine was mapped: no day, and its sets not projected yet.
    await store_hevy_workout(sessionmaker, alice.id, raw, skipped={"no_link": 2})

    if order == "edit first":
        async with _side_by_side() as start, sessionmaker.begin() as session:
            # The edit's first half: its program held, and a write that takes the version row.
            await session.execute(
                text("SELECT id FROM programs WHERE id = :p FOR UPDATE"), {"p": program_id}
            )
            await session.execute(
                text("UPDATE programs SET weeks = weeks WHERE id = :p"), {"p": program_id}
            )
            writer = start(reproject(sessionmaker, alice.id, None, NOW))
            ((_, statement),) = await _waiting_or_done(engine, writer)
            assert not writer.done()
            assert _programs_held(statement), statement
            content = await _without_the_last_day(session, alice.id, program_id)
            written = await ProgramRepository(session, alice.id).change(
                program_id, content, source=ChangeSource.USER
            )
            assert written is not None
            assert written.created
        assert await writer == Reprojected(workouts=1, changed=1)
    else:
        paused, release = asyncio.Event(), asyncio.Event()

        async def held(*args: Any, **kwargs: Any) -> Any:
            # The workout is held; the writes that take the version row come next.
            paused.set()
            await release.wait()
            return await write_projection(*args, **kwargs)

        monkeypatch.setattr(reproject_module, "write_projection", held)
        async with _side_by_side() as start:
            writer = start(reproject(sessionmaker, alice.id, None, NOW))
            try:  # the writer is let go also when an assertion fails, so nothing hangs
                await asyncio.wait_for(paused.wait(), timeout=10)
                edit = start(_remove_the_last_day(sessionmaker, alice.id, program_id))
                ((_, statement),) = await _waiting_or_done(engine, edit)
                assert not edit.done()
                assert "FROM programs" in statement, statement
                assert "FOR UPDATE" in statement, statement
            finally:
                release.set()
            assert await writer == Reprojected(workouts=1, changed=1)
            await edit

    async with sessionmaker() as session:
        day = await session.scalar(
            select(WorkoutRow.program_day_id).where(WorkoutRow.user_id == alice.id)
        )
    assert day is None
