"""Users with an active program, their sessions and other rows, for what reads or writes a weekly
review through the database (P9.5)."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import create_user
from tests.support.reviews import ID, ex, program
from trainsync.modules.training.models import (
    Program,
    ProgramDay,
    ProgramExercise,
    ProgramVersion,
    Workout,
    WorkoutSet,
    WorkoutSource,
)
from trainsync.modules.training.program_snapshot import ProgramSnapshot, snapshot_of
from trainsync.modules.training.repository import ProgramRepository

Sessions = async_sessionmaker[AsyncSession]
SQUAT, BENCH = ID["back-squat"], ID["bench-press"]
WRITTEN = datetime(2026, 11, 1, 12, tzinfo=UTC)  # version 1 of a lifter's program


@dataclass(frozen=True)
class Lifter:
    """A user with an active program, and the rows of it."""

    id: int
    zone: ZoneInfo
    program: int
    days: list[int]


async def add_program(
    session: AsyncSession, user_id: int, content: ProgramSnapshot, *, active: bool = True
) -> tuple[int, list[int]]:
    """A program with this content, as the routes make one; its id and its days'."""
    row = Program(
        name=content.name,
        goal=content.goal.value,
        days_per_week=len(content.days),
        weeks=content.weeks,
        active=active,
    )
    days = [
        (
            ProgramDay(day_index=index, name=day.name),
            [ProgramExercise(**e.model_dump()) for e in day.exercises],
        )
        for index, day in enumerate(content.days)
    ]
    await ProgramRepository(session, user_id).add(row, days)
    return row.id, [day.id for day, _ in days]


async def add_lifter(
    sessionmaker: Sessions,
    email: str,
    zone: ZoneInfo,
    kg: float = 60,
    content: ProgramSnapshot | None = None,
) -> Lifter:
    """An older program first, then the active one: a squat day and a bench press day, unless
    another content is given."""
    user = await create_user(sessionmaker, email, timezone=zone.key)
    async with sessionmaker.begin() as session:
        await add_program(session, user.id, program([ex(SQUAT, 1, 1, 1)]), active=False)
        two_days = program([ex(SQUAT, 3, 5, 8, kg)], [ex(BENCH, 5, 5, 5, kg)])
        made, days = await add_program(session, user.id, content or two_days)
    await date_versions(sessionmaker, made, WRITTEN)
    return Lifter(user.id, zone, made, days)


async def content_of(sessionmaker: Sessions, who: Lifter) -> tuple[int, ProgramSnapshot]:
    """The active program's version and content, as its rows hold them now."""
    async with sessionmaker() as session:
        tree = await ProgramRepository(session, who.id).tree(who.program)
    assert tree is not None
    return tree.program.current_version, snapshot_of(tree.program, tree.days)


async def date_versions(sessionmaker: Sessions, program_id: int, *times: datetime) -> None:
    """Versions 1, 2, … of the program written at these times."""
    async with sessionmaker.begin() as session:
        for number, at in enumerate(times, start=1):
            await session.execute(
                update(ProgramVersion)
                .where(ProgramVersion.program_id == program_id, ProgramVersion.version == number)
                .values(created_at=at)
            )


async def train(
    sessionmaker: Sessions,
    who: Lifter,
    at: datetime,
    exercise_id: int,
    kg: float,
    *reps: int,
    day_id: int | None = None,
    rpe: float | None = None,
    warmup: bool = False,
    source: WorkoutSource = WorkoutSource.APP,
    ended: bool = True,
) -> int:
    """A workout with sets of one exercise, or with none; its id."""
    async with sessionmaker.begin() as session:
        workout = Workout(
            user_id=who.id,
            client_id=uuid.uuid4(),
            started_at=at,
            ended_at=at + timedelta(hours=1) if ended else None,
            program_day_id=day_id,
            source=source.value,
        )
        session.add(workout)
        await session.flush()
        session.add_all(
            WorkoutSet(
                user_id=who.id,
                client_id=uuid.uuid4(),
                workout_id=workout.id,
                exercise_id=exercise_id,
                set_index=index,
                reps=count,
                weight_kg=Decimal(str(kg)),
                rpe=None if rpe is None else Decimal(str(rpe)),
                is_warmup=warmup,
                completed_at=at,
            )
            for index, count in enumerate(reps)
        )
        return workout.id


async def add_rows(sessionmaker: Sessions, *rows: object) -> None:
    async with sessionmaker.begin() as session:
        session.add_all(rows)
