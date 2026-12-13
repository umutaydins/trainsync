"""P9.4, ADR 0043: program versions in the repository.

Two users throughout (ADR 0035): Alice's and Bob's programs, versions and workouts are kept apart.
Every change of a program's content goes through `ProgramRepository.change`: the program row
locked first, the content compared under the lock, nothing written when equal, else one version
numbered `current_version + 1`, the days kept by place.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.support.accounts import Account, create_user
from trainsync.modules.stats.adherence import adherence
from trainsync.modules.stats.cache import data_version
from trainsync.modules.stats.periods import Window
from trainsync.modules.stats.scope import Scope
from trainsync.modules.training.models import (
    ChangeSource,
    Program,
    ProgramDay,
    ProgramExercise,
    ProgramGoal,
    ProgramVersion,
    Progression,
    Workout,
    WorkoutSource,
)
from trainsync.modules.training.program_snapshot import (
    ProgramSnapshot,
    SnapshotDay,
    SnapshotExercise,
    snapshot_of,
)
from trainsync.modules.training.repository import (
    ExerciseRepository,
    ImportedWorkout,
    ProgramRepository,
    WorkoutRepository,
    WrittenVersion,
)

pytestmark = pytest.mark.integration

T0 = datetime(2026, 12, 7, 18, 0, tzinfo=UTC)


async def _exercise(
    sessionmaker: async_sessionmaker[AsyncSession], account: Account, slug: str
) -> int:
    """A built-in exercise of the library, which both users see."""
    async with sessionmaker() as session:
        found = await ExerciseRepository(session, account.id).by_slug(slug)
    assert found is not None
    return found.id


async def _first_day(
    sessionmaker: async_sessionmaker[AsyncSession], account: Account, program_id: int
) -> int:
    async with sessionmaker() as session:
        tree = await ProgramRepository(session, account.id).tree(program_id)
    assert tree is not None
    return tree.days[0][0].id


def _planned(exercise_id: int, sets: int = 3, kg: str | None = None) -> ProgramExercise:
    return ProgramExercise(
        exercise_id=exercise_id,
        sets=sets,
        rep_min=8,
        rep_max=12,
        rest_seconds=90,
        start_weight_kg=None if kg is None else Decimal(kg),
    )


async def _add_program(
    sessionmaker: async_sessionmaker[AsyncSession],
    account: Account,
    name: str,
    days: list[tuple[ProgramDay, list[ProgramExercise]]],
) -> Program:
    async with sessionmaker.begin() as session:
        return await ProgramRepository(session, account.id).add(
            Program(name=name, goal="strength", days_per_week=len(days), weeks=8), days
        )


async def _versions(sessionmaker: async_sessionmaker[AsyncSession]) -> list[ProgramVersion]:
    async with sessionmaker() as session:
        rows = await session.scalars(
            select(ProgramVersion).order_by(ProgramVersion.program_id, ProgramVersion.version)
        )
        return list(rows)


async def _content(
    sessionmaker: async_sessionmaker[AsyncSession], account: Account, program_id: int
) -> ProgramSnapshot:
    """The program's content as its rows hold it now, read in a session of its own."""
    async with sessionmaker() as session:
        tree = await ProgramRepository(session, account.id).tree(program_id)
    assert tree is not None
    return snapshot_of(tree.program, tree.days)


def _ex(exercise_id: int, sets: int = 3, kg: str | None = None) -> SnapshotExercise:
    """A planned exercise as a content holds it; the dose of `_planned` by default."""
    return SnapshotExercise(
        exercise_id=exercise_id,
        sets=sets,
        rep_min=8,
        rep_max=12,
        rest_seconds=90,
        start_weight_kg=None if kg is None else Decimal(kg),
        progression=Progression.DOUBLE,
    )


def _day(
    name: str,
    *exercises: SnapshotExercise,
    weekday: int | None = None,
    start_time: time | None = None,
) -> SnapshotDay:
    return SnapshotDay(name=name, weekday=weekday, start_time=start_time, exercises=exercises)


def _snapshot(name: str, *days: SnapshotDay, weeks: int = 8) -> ProgramSnapshot:
    return ProgramSnapshot(format=1, name=name, goal=ProgramGoal.STRENGTH, weeks=weeks, days=days)


async def _change(
    sessionmaker: async_sessionmaker[AsyncSession],
    account: Account,
    program_id: int,
    content: ProgramSnapshot,
    *,
    source: ChangeSource = ChangeSource.USER,
    reason: str | None = None,
) -> WrittenVersion | None:
    async with sessionmaker.begin() as session:
        return await ProgramRepository(session, account.id).change(
            program_id, content, source=source, reason=reason
        )


async def _program(
    sessionmaker: async_sessionmaker[AsyncSession], account: Account, program_id: int
) -> Program:
    async with sessionmaker() as session:
        program = await ProgramRepository(session, account.id).get(program_id)
    assert program is not None
    return program


async def test_a_new_program_has_its_first_version(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    bench = await _exercise(sessionmaker, alice, "bench-press")
    squat = await _exercise(sessionmaker, alice, "back-squat")
    row = await _exercise(sessionmaker, alice, "barbell-row")
    # Given out of place: the second day first, so the version must sort by `day_index`.
    lower = ProgramDay(day_index=1, name="Lower", weekday=3)
    upper = ProgramDay(day_index=0, name="Upper", start_time=time(7, 30, 15))
    mine = await _add_program(
        sessionmaker,
        alice,
        "A's plan",
        [
            (lower, [_planned(squat, kg="100")]),
            (upper, [_planned(bench, kg="60.25"), _planned(row)]),
        ],
    )
    theirs = await _add_program(
        sessionmaker,
        bob,
        "B's plan",
        [(ProgramDay(day_index=0, name="Full"), [_planned(squat, sets=5)])],
    )

    versions = await _versions(sessionmaker)
    assert [(v.user_id, v.program_id, v.version) for v in versions] == [
        (alice.id, mine.id, 1),
        (bob.id, theirs.id, 1),
    ]
    first, other = versions
    assert (first.change_source, first.reason, first.restored_version) == ("user", None, None)
    assert (mine.current_version, theirs.current_version) == (1, 1)
    # The content as written: days by place, the weight as a number, the server's default
    # progression, the start time.
    stored = ProgramSnapshot.model_validate(first.snapshot)
    assert [d.name for d in stored.days] == ["Upper", "Lower"]
    assert [[e.exercise_id for e in d.exercises] for d in stored.days] == [[bench, row], [squat]]
    assert first.snapshot["days"][0]["exercises"][0]["start_weight_kg"] == 60.25
    assert first.snapshot["days"][0]["start_time"] == "07:30:15"
    assert {e.progression for d in stored.days for e in d.exercises} == {"double"}
    assert stored == await _content(sessionmaker, alice, mine.id)
    assert first.snapshot == stored.model_dump(mode="json")
    assert ProgramSnapshot.model_validate(other.snapshot) == await _content(
        sessionmaker, bob, theirs.id
    )
    # Bob cannot read Alice's version, nor Alice Bob's.
    async with sessionmaker() as session:
        assert await ProgramRepository(session, bob.id).version(mine.id, 1) is None
        assert await ProgramRepository(session, alice.id).version(theirs.id, 1) is None
        found = await ProgramRepository(session, alice.id).version(mine.id, 1)
        assert found is not None
        assert found.id == first.id


async def _start(
    sessionmaker: async_sessionmaker[AsyncSession],
    account: Account,
    client_id: uuid.UUID,
    day_id: int | None,
) -> Workout:
    async with sessionmaker.begin() as session:
        workout, _ = await WorkoutRepository(session, account.id).start(client_id, T0, day_id)
        return workout


async def _version_of(
    sessionmaker: async_sessionmaker[AsyncSession], workout_id: int
) -> int | None:
    async with sessionmaker() as session:
        return await session.scalar(
            select(Workout.program_version_id).where(Workout.id == workout_id)
        )


async def test_a_workout_keeps_the_version_it_started_under(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    bench = await _exercise(sessionmaker, alice, "bench-press")
    mine = await _add_program(
        sessionmaker,
        alice,
        "A's plan",
        [(ProgramDay(day_index=0, name="Upper"), [_planned(bench)])],
    )
    theirs = await _add_program(
        sessionmaker, bob, "B's plan", [(ProgramDay(day_index=0, name="Push"), [_planned(bench)])]
    )
    my_day = await _first_day(sessionmaker, alice, mine.id)
    their_day = await _first_day(sessionmaker, bob, theirs.id)
    my_v1, their_v1 = (v.id for v in await _versions(sessionmaker))

    first = uuid.uuid4()
    started = await _start(sessionmaker, alice, first, my_day)
    assert await _version_of(sessionmaker, started.id) == my_v1
    free = await _start(sessionmaker, alice, uuid.uuid4(), None)
    assert await _version_of(sessionmaker, free.id) is None
    bobs = await _start(sessionmaker, bob, uuid.uuid4(), their_day)
    assert await _version_of(sessionmaker, bobs.id) == their_v1

    # An edit moves Alice's program to version 2: a new start from the same day follows it, the
    # workout already started keeps version 1, and so does a repeat of its start.
    heavier = (await _content(sessionmaker, alice, mine.id)).model_copy(
        update={"days": (_day("Upper", _ex(bench, sets=4)),)}
    )
    assert await _change(sessionmaker, alice, mine.id, heavier) == WrittenVersion(2, created=True)
    v2 = (await _versions(sessionmaker))[1]
    assert (v2.program_id, v2.version) == (mine.id, 2)
    later = await _start(sessionmaker, alice, uuid.uuid4(), my_day)
    assert await _version_of(sessionmaker, later.id) == v2.id
    again = await _start(sessionmaker, alice, first, my_day)
    assert again.id == started.id
    assert await _version_of(sessionmaker, started.id) == my_v1
    assert await _version_of(sessionmaker, bobs.id) == their_v1

    # An imported workout has none, even with a program active.
    async with sessionmaker.begin() as session:
        await ProgramRepository(session, alice.id).activate(mine.id)
        imported, _ = await WorkoutRepository(session, alice.id).lock_imported(
            ImportedWorkout(uuid.uuid4(), T0, T0, "", WorkoutSource.HEVY)
        )
    assert await _version_of(sessionmaker, imported.id) is None


async def test_a_deleted_program_takes_its_versions_and_keeps_its_workouts(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    bench = await _exercise(sessionmaker, alice, "bench-press")
    gone = await _add_program(
        sessionmaker, alice, "Old", [(ProgramDay(day_index=0, name="Upper"), [_planned(bench)])]
    )
    kept = await _add_program(
        sessionmaker, alice, "New", [(ProgramDay(day_index=0, name="Full"), [_planned(bench)])]
    )
    theirs = await _add_program(
        sessionmaker, bob, "B's", [(ProgramDay(day_index=0, name="Push"), [_planned(bench)])]
    )
    day = await _first_day(sessionmaker, alice, gone.id)
    workout = await _start(sessionmaker, alice, uuid.uuid4(), day)
    assert await _version_of(sessionmaker, workout.id) is not None

    async with sessionmaker.begin() as session:
        assert await ProgramRepository(session, bob.id).delete(gone.id) is False
        assert await ProgramRepository(session, alice.id).delete(gone.id) is True

    assert [(v.program_id, v.version) for v in await _versions(sessionmaker)] == [
        (kept.id, 1),
        (theirs.id, 1),
    ]
    async with sessionmaker() as session:
        row = await session.scalar(select(Workout).where(Workout.id == workout.id))
    assert row is not None
    assert (row.program_day_id, row.program_version_id) == (None, None)


# ---------------------------------------------------------------- one versioned write (part 2)


async def test_an_edit_writes_one_version_with_the_new_content(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    bench = await _exercise(sessionmaker, alice, "bench-press")
    squat = await _exercise(sessionmaker, alice, "back-squat")
    row = await _exercise(sessionmaker, alice, "barbell-row")
    mine = await _add_program(
        sessionmaker,
        alice,
        "A's plan",
        [
            (ProgramDay(day_index=0, name="Upper"), [_planned(bench, kg="60")]),
            (ProgramDay(day_index=1, name="Lower"), [_planned(squat, kg="100")]),
        ],
    )
    theirs = await _add_program(
        sessionmaker, bob, "B's plan", [(ProgramDay(day_index=0, name="Full"), [_planned(squat)])]
    )
    bobs_content = await _content(sessionmaker, bob, theirs.id)

    # The name, the weeks, every day and a new day: many rows, one version.
    content = _snapshot(
        "A's plan, heavier",
        _day("Upper A", _ex(bench, kg="60"), _ex(row), weekday=0, start_time=time(18)),
        _day("Lower", _ex(squat, sets=4, kg="110")),
        _day(
            "Arms",
            SnapshotExercise(
                exercise_id=row,
                sets=2,
                rep_min=10,
                rep_max=15,
                rest_seconds=60,
                start_weight_kg=Decimal("32.5"),
                progression=Progression.NONE,
            ),
            weekday=4,
            start_time=time(6, 45),
        ),
        weeks=10,
    )
    written = await _change(
        sessionmaker,
        alice,
        mine.id,
        content,
        source=ChangeSource.ENGINE,
        reason="Squat moved up",
    )

    assert written == WrittenVersion(2, created=True)
    versions = await _versions(sessionmaker)
    assert [(v.user_id, v.program_id, v.version) for v in versions] == [
        (alice.id, mine.id, 1),
        (alice.id, mine.id, 2),
        (bob.id, theirs.id, 1),
    ]
    new = versions[1]
    assert (new.change_source, new.reason, new.restored_version) == (
        "engine",
        "Squat moved up",
        None,
    )
    assert ProgramSnapshot.model_validate(new.snapshot) == content
    assert new.snapshot == content.model_dump(mode="json")
    assert await _content(sessionmaker, alice, mine.id) == content  # the rows hold it
    program = await _program(sessionmaker, alice, mine.id)
    assert (program.current_version, program.days_per_week, program.weeks) == (2, 3, 10)
    # Bob's program is untouched, and Bob cannot change Alice's.
    assert await _content(sessionmaker, bob, theirs.id) == bobs_content
    assert await _change(sessionmaker, bob, mine.id, bobs_content) is None
    assert await _content(sessionmaker, alice, mine.id) == content
    assert len(await _versions(sessionmaker)) == 3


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


def _writes(seen: list[str]) -> list[str]:
    return [s for s in seen if s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))]


async def test_an_edit_that_changes_nothing_writes_nothing(
    engine: AsyncEngine, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    bench = await _exercise(sessionmaker, alice, "bench-press")
    mine = await _add_program(
        sessionmaker,
        alice,
        "A's plan",
        [
            (
                ProgramDay(day_index=0, name="Upper", weekday=0, start_time=time(7, 30, 15)),
                [_planned(bench, kg="100")],
            ),
            (ProgramDay(day_index=1, name="Rest"), []),
        ],
    )
    async with sessionmaker() as session:
        before = await data_version(session, alice.id)
    # The column holds 100.00; the same content written as 100 is no change.
    same = _snapshot(
        "A's plan",
        _day("Upper", _ex(bench, kg="100"), weekday=0, start_time=time(7, 30, 15)),
        _day("Rest"),
    )
    assert (await _content(sessionmaker, alice, mine.id)).days[0].exercises[0].start_weight_kg == (
        Decimal("100.00")
    )

    with _statements(engine) as seen:
        written = await _change(sessionmaker, alice, mine.id, same)

    assert written == WrittenVersion(1, created=False)
    assert _writes(seen) == []
    assert [(v.program_id, v.version) for v in await _versions(sessionmaker)] == [(mine.id, 1)]
    async with sessionmaker() as session:
        assert await data_version(session, alice.id) == before


async def test_the_program_is_locked_before_anything_is_written(
    engine: AsyncEngine, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    """Lesson 66: a writer of a user's rows takes its own row first, so it holds no
    `user_data_versions` row while it waits. An edit locks its program; an activation locks the
    programs it changes, in id order."""
    alice = await create_user(sessionmaker, "alice@example.com")
    bench = await _exercise(sessionmaker, alice, "bench-press")
    first = await _add_program(
        sessionmaker, alice, "First", [(ProgramDay(day_index=0, name="Upper"), [_planned(bench)])]
    )
    second = await _add_program(
        sessionmaker, alice, "Second", [(ProgramDay(day_index=0, name="Full"), [_planned(bench)])]
    )
    async with sessionmaker.begin() as session:
        await ProgramRepository(session, alice.id).activate(second.id)

    edited = _snapshot("First", _day("Upper", _ex(bench, sets=5)), _day("Lower", _ex(bench)))
    with _statements(engine) as seen:
        assert await _change(sessionmaker, alice, first.id, edited) == WrittenVersion(2, True)
    assert "FROM programs" in seen[0]
    assert "FOR UPDATE" in seen[0]
    assert _writes(seen)  # it did write, after the lock

    with _statements(engine) as seen:
        async with sessionmaker.begin() as session:
            await ProgramRepository(session, alice.id).activate(first.id)
    assert "FROM programs" in seen[0]
    assert "ORDER BY programs.id FOR UPDATE" in seen[0]
    assert len(_writes(seen)) == 2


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


async def test_two_edits_of_one_program_are_numbered_one_after_the_other(
    engine: AsyncEngine, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    bench = await _exercise(sessionmaker, alice, "bench-press")
    day = [(ProgramDay(day_index=0, name="Upper"), [_planned(bench)])]
    mine = await _add_program(sessionmaker, alice, "A's plan", day)
    theirs = await _add_program(
        sessionmaker, bob, "B's plan", [(ProgramDay(day_index=0, name="Push"), [_planned(bench)])]
    )

    async with _side_by_side() as start, sessionmaker.begin() as session:  # the first edit
        repo = ProgramRepository(session, alice.id)
        one = _snapshot("One", _day("Upper", _ex(bench)))
        assert await repo.change(mine.id, one, source=ChangeSource.USER) == WrittenVersion(2, True)
        # Bob's edit of his own program does not wait.
        bobs = start(
            _change(sessionmaker, bob, theirs.id, _snapshot("B2", _day("Push", _ex(bench))))
        )
        assert await _waiting_or_done(engine, bobs) == []
        assert await bobs == WrittenVersion(2, created=True)
        # A second edit of Alice's program waits at the program row, before it reads anything.
        second = start(
            _change(sessionmaker, alice, mine.id, _snapshot("Two", _day("Upper", _ex(bench))))
        )
        waiting = await _waiting_or_done(engine, second)
        assert not second.done()
        ((_, statement),) = waiting
        assert "FROM programs" in statement
        assert "FOR UPDATE" in statement
    assert await second == WrittenVersion(3, created=True)

    # The same content from two writers at once: the second compares it with what the first
    # committed, under the lock, and writes nothing.
    async with _side_by_side() as start, sessionmaker.begin() as session:
        three = _snapshot("Three", _day("Upper", _ex(bench)))
        repo = ProgramRepository(session, alice.id)
        assert await repo.change(mine.id, three, source=ChangeSource.USER) == WrittenVersion(
            4, True
        )
        again = start(_change(sessionmaker, alice, mine.id, three))
        assert await _waiting_or_done(engine, again)
        assert not again.done()
    assert await again == WrittenVersion(4, created=False)

    versions = await _versions(sessionmaker)
    assert [(v.program_id, v.version, v.snapshot["name"]) for v in versions] == [
        (mine.id, 1, "A's plan"),
        (mine.id, 2, "One"),
        (mine.id, 3, "Two"),
        (mine.id, 4, "Three"),
        (theirs.id, 1, "B's plan"),
        (theirs.id, 2, "B2"),
    ]
    assert (await _program(sessionmaker, alice, mine.id)).current_version == 4


async def _activate(
    sessionmaker: async_sessionmaker[AsyncSession], account: Account, program_id: int
) -> None:
    async with sessionmaker.begin() as session:
        await ProgramRepository(session, account.id).activate(program_id)


async def test_an_activation_beside_an_edit_does_not_deadlock(
    engine: AsyncEngine, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    """The plan's reproduction (Q10, A10): Alice's edit of a program holds its row; her activation
    of it, while another program is active, comes next. Without its locks taken first in id
    order the activation's first update held the other program and, by the trigger of ADR 0038,
    her data version row, and waited for the edited program; the edit then waited for that row."""
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    bench = await _exercise(sessionmaker, alice, "bench-press")
    active = await _add_program(
        sessionmaker, alice, "Active", [(ProgramDay(day_index=0, name="Full"), [_planned(bench)])]
    )
    edited = await _add_program(
        sessionmaker, alice, "Edited", [(ProgramDay(day_index=0, name="Upper"), [_planned(bench)])]
    )
    assert active.id < edited.id  # the activation locks the active one first, then waits
    theirs = await _add_program(
        sessionmaker, bob, "B's", [(ProgramDay(day_index=0, name="Push"), [_planned(bench)])]
    )
    await _activate(sessionmaker, alice, active.id)

    async with _side_by_side() as start, sessionmaker.begin() as session:
        # The edit has locked its program.
        await session.execute(select(Program.id).where(Program.id == edited.id).with_for_update())
        # Bob's activation does not wait for Alice's rows.
        bobs = start(_activate(sessionmaker, bob, theirs.id))
        assert await _waiting_or_done(engine, bobs) == []
        await bobs
        activation = start(_activate(sessionmaker, alice, edited.id))
        waiting = await _waiting_or_done(engine, activation)
        assert not activation.done()
        ((_, statement),) = waiting
        assert "FOR UPDATE" in statement  # at its lock, before it wrote anything
        renamed = _snapshot("Edited, renamed", _day("Upper", _ex(bench)))
        written = await ProgramRepository(session, alice.id).change(
            edited.id, renamed, source=ChangeSource.USER
        )
        assert written == WrittenVersion(2, created=True)
    await activation

    assert [
        (p.active, p.current_version)
        for p in (
            await _program(sessionmaker, alice, active.id),
            await _program(sessionmaker, alice, edited.id),
        )
    ] == [(False, 1), (True, 2)]
    assert (await _program(sessionmaker, bob, theirs.id)).active is True


async def _days(
    sessionmaker: async_sessionmaker[AsyncSession], account: Account, program_id: int
) -> list[tuple[int, list[int]]]:
    """Each day's id and its planned exercises' ids, by place."""
    async with sessionmaker() as session:
        tree = await ProgramRepository(session, account.id).tree(program_id)
    assert tree is not None
    return [(day.id, [e.id for e in planned]) for day, planned in tree.days]


async def _day_of(sessionmaker: async_sessionmaker[AsyncSession], workout_id: int) -> int | None:
    async with sessionmaker() as session:
        return await session.scalar(select(Workout.program_day_id).where(Workout.id == workout_id))


async def test_days_keep_their_place_and_their_workouts(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """A1, ADR 0043: a day is its place. Kept places keep their rows and their workouts, so the
    rotation and the adherence go on counting; a removed day's workouts lose the link, and a day
    added later at that place is a new row they are not bound to again."""
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    bench = await _exercise(sessionmaker, alice, "bench-press")
    row = await _exercise(sessionmaker, alice, "barbell-row")
    squat = await _exercise(sessionmaker, alice, "back-squat")
    async with sessionmaker.begin() as session:
        mine = await ProgramRepository(session, alice.id).add(
            Program(
                name="PPL",
                goal="strength",
                days_per_week=3,
                weeks=8,
                created_at=T0 - timedelta(days=7),
            ),
            [
                (ProgramDay(day_index=0, name="Push"), [_planned(bench)]),
                (ProgramDay(day_index=1, name="Pull"), [_planned(row)]),
                (ProgramDay(day_index=2, name="Legs"), [_planned(squat)]),
            ],
        )
    theirs = await _add_program(
        sessionmaker, bob, "B's", [(ProgramDay(day_index=0, name="Full"), [_planned(squat)])]
    )
    await _activate(sessionmaker, alice, mine.id)
    before = await _days(sessionmaker, alice, mine.id)
    (push, push_planned), (pull, pull_planned), (legs, _) = before
    done = []
    for day in (push, pull, legs):
        workout = await _start(sessionmaker, alice, uuid.uuid4(), day)
        if day != legs:  # the last one is still open
            async with sessionmaker.begin() as session:
                await WorkoutRepository(session, alice.id).finish(workout.id, T0)
        done.append(workout)
    bobs_day = await _first_day(sessionmaker, bob, theirs.id)
    bobs_workout = await _start(sessionmaker, bob, uuid.uuid4(), bobs_day)
    window = Window(date(2026, 12, 1), date(2026, 12, 13))
    scope = Scope(alice.id, ZoneInfo("UTC"), ())

    async def done_sessions() -> int:
        async with sessionmaker() as session:
            found = await adherence(session, scope, window)
        assert found is not None
        return found.done_sessions

    assert await done_sessions() == 3

    # Push renamed (its exercises as they were), Pull's exercises changed, Legs removed.
    edited = _snapshot(
        "PPL",
        _day("Push A", _ex(bench)),
        _day("Pull", _ex(row, sets=4), _ex(bench, sets=2)),
    )
    assert await _change(sessionmaker, alice, mine.id, edited) == WrittenVersion(2, True)

    after = await _days(sessionmaker, alice, mine.id)
    assert [day_id for day_id, _ in after] == [push, pull]
    assert after[0][1] == push_planned  # an unchanged day keeps its planned rows
    assert not set(after[1][1]) & set(pull_planned)  # a changed day's are new
    assert [await _day_of(sessionmaker, w.id) for w in done] == [push, pull, None]
    assert await done_sessions() == 2  # Push and Pull still count; Legs' workout lost its day
    async with sessionmaker() as session:
        latest = await WorkoutRepository(session, alice.id).latest_for_days([push, pull])
    assert latest is not None
    assert latest.id == done[1].id

    # Legs comes back: a new row, which the workout that lost its day is not bound to.
    again = edited.model_copy(update={"days": (*edited.days, _day("Legs", _ex(squat)))})
    assert await _change(sessionmaker, alice, mine.id, again) == WrittenVersion(3, True)
    ids = [day_id for day_id, _ in await _days(sessionmaker, alice, mine.id)]
    assert ids[:2] == [push, pull]
    assert len(ids) == 3
    assert ids[2] != legs
    assert await _day_of(sessionmaker, done[2].id) is None
    assert await _day_of(sessionmaker, bobs_workout.id) == bobs_day
