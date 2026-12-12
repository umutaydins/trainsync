"""P9.4, ADR 0043: program versions in the repository.

Two users throughout (ADR 0035): Alice's and Bob's programs, versions and workouts are kept apart.
"""

import uuid
from datetime import UTC, datetime, time
from decimal import Decimal

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, create_user
from trainsync.modules.training.models import (
    Program,
    ProgramDay,
    ProgramExercise,
    ProgramVersion,
    Workout,
    WorkoutSource,
)
from trainsync.modules.training.program_snapshot import ProgramSnapshot, snapshot_of
from trainsync.modules.training.repository import (
    ExerciseRepository,
    ImportedWorkout,
    ProgramRepository,
    WorkoutRepository,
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

    # Alice's program moves to version 2 (as an edit will, P9.4 part 2): a new start follows it,
    # the workout already started keeps version 1, and so does a repeat of its start.
    async with sessionmaker.begin() as session:
        v2 = ProgramVersion(
            user_id=alice.id,
            program_id=mine.id,
            version=2,
            snapshot=(await _content(sessionmaker, alice, mine.id)).model_dump(mode="json"),
            change_source="user",
        )
        session.add(v2)
        await session.flush()
        await session.execute(
            update(Program).where(Program.id == mine.id).values(current_version=2)
        )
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
