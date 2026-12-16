"""P9.5, ADR 0045 ("Locks"): every transaction that writes proposals and a program takes the program
row first, then proposal rows, then the program's content, so that approvals, the weekly review, a
hand edit and the user's Hevy writers take turns at the program row and none overwrites another.
"""

import asyncio
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from arq import Retry
from fastapi import HTTPException
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.support.hevy_links import NoQueue
from tests.support.lifters import (
    BENCH,
    SQUAT,
    Lifter,
    Sessions,
    add_lifter,
    content_of,
    train,
)
from tests.support.proposals import SUNDAY, add_proposal, sets_change, volume_reason
from tests.support.reviews import ID, ex, program
from trainsync.core.settings import Settings
from trainsync.modules.proposals.approval import Approved, approve
from trainsync.modules.proposals.models import Proposal
from trainsync.modules.proposals.tasks import PROPOSALS_CTX_KEY, ProposalDeps, review_program
from trainsync.modules.training.models import ChangeSource, Workout, WorkoutSource
from trainsync.modules.training.program_snapshot import ProgramSnapshot
from trainsync.modules.training.repository import ProgramRepository

NOW = datetime(2026, 12, 14, 4, 37, tzinfo=UTC)
LOS_ANGELES = ZoneInfo("America/Los_Angeles")
PRESS = ID["overhead-press"]
BEFORE = program([ex(SQUAT, 3, 5, 8, 80), ex(PRESS, 3, 8, 10, 90)], [ex(BENCH, 3, 5, 8, 60)])
# A hand edit of the bench press.
EDITED = program([ex(SQUAT, 3, 5, 8, 80), ex(PRESS, 3, 8, 10, 90)], [ex(BENCH, 5, 5, 8, 60)])


@pytest.fixture
async def alice(sessionmaker: Sessions) -> Lifter:
    """The squat missed its minimum twice, the press went past its range at 100 kg twice: one
    proposal that asks and one change of 5 % that the review may make itself."""
    who = await add_lifter(sessionmaker, "alice@example.com", LOS_ANGELES, content=BEFORE)
    for day in (8, 10):
        at = datetime(2026, 12, day, 18, tzinfo=UTC)
        await train(sessionmaker, who, at, SQUAT, 100, 5, 5, 4, day_id=who.days[0])
        await train(
            sessionmaker, who, at.replace(hour=20), PRESS, 100, 12, 12, 12, day_id=who.days[0]
        )
    return who


def _ctx(sessionmaker: Sessions, settings: Settings, *, auto_apply: bool) -> dict[str, Any]:
    settings = settings.model_copy(update={"auto_apply_minor": auto_apply})
    return {PROPOSALS_CTX_KEY: ProposalDeps(sessionmaker, settings, lambda: NOW, NoQueue())}


async def _proposal(sessionmaker: Sessions, who: Lifter) -> int:
    """A pending one: the squat's 3 sets become 4."""
    return await add_proposal(
        sessionmaker, who.id, who.program, [sets_change(SQUAT, 3, 4)], [volume_reason()]
    )


async def _statuses(sessionmaker: Sessions, who: Lifter) -> list[tuple[str, int | None]]:
    async with sessionmaker() as session:
        rows = await session.execute(
            select(Proposal.status, Proposal.base_version)
            .where(Proposal.user_id == who.id)
            .order_by(Proposal.id)
        )
        return [(status, base) for status, base in rows]


# ---------------------------------------------------------------- the order of the statements


@contextmanager
def _transactions(engine: AsyncEngine) -> Iterator[list[list[str]]]:
    """Per transaction, in order: `lock <table>` for a read that locks its rows, however weakly,
    and `write <table>`. Plain reads are left out."""
    found: list[list[str]] = []

    def begin(_connection: object) -> None:
        found.append([])

    def record(_conn: object, _cursor: object, statement: str, *_: object) -> None:
        sql = " ".join(statement.split())
        written = re.match(r"(?:INSERT INTO|UPDATE|DELETE FROM) (\w+)", sql)
        if written:
            found[-1].append(f"write {written[1]}")
        elif re.search(r" FOR (NO KEY UPDATE|UPDATE|SHARE|KEY SHARE)$", sql):
            locked = re.search(r" FROM (\w+)", sql)
            assert locked is not None
            found[-1].append(f"lock {locked[1]}")

    event.listen(engine.sync_engine, "begin", begin)
    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield found
    finally:
        event.remove(engine.sync_engine, "begin", begin)
        event.remove(engine.sync_engine, "before_cursor_execute", record)


async def test_an_approval_locks_the_program_then_the_proposal_then_writes(
    engine: AsyncEngine, sessionmaker: Sessions, alice: Lifter
) -> None:
    proposal = await _proposal(sessionmaker, alice)
    with _transactions(engine) as made:
        async with sessionmaker.begin() as session:
            await approve(session, alice.id, proposal, None, NOW)
    (steps,) = made
    assert steps[:2] == ["lock programs", "lock proposals"]
    # `change` takes the lock again, which the transaction has; the proposal's row is its own too.
    assert set(steps[2:]) == {
        "lock programs",
        "write program_exercises",
        "write programs",
        "write program_versions",
        "write proposals",
    }


async def test_a_review_writes_the_proposals_under_the_program_then_the_content(
    engine: AsyncEngine, sessionmaker: Sessions, integration_settings: Settings, alice: Lifter
) -> None:
    """Three transactions: what waited expires, with no lock on a program; the read, with none at
    all; and the write, for an applied proposal, one that waits and version 2."""
    ctx = _ctx(sessionmaker, integration_settings, auto_apply=True)
    with _transactions(engine) as made:
        assert await review_program(ctx, alice.id, SUNDAY) == "proposed"
    expiry, read, write = made
    assert (expiry, read) == (["write proposals"], [])
    assert write[:4] == ["lock programs", "write proposals", "write proposals", "lock programs"]
    assert set(write[4:]) == {
        "write program_exercises",
        "write programs",
        "write program_versions",
    }


# ---------------------------------------------------------------- side by side


async def _until_waiting(engine: AsyncEngine, task: asyncio.Task[Any]) -> str:
    """Polls until a backend waits for a lock that the test's own open transaction holds: the
    statement it waits in. The bound only makes a hang fail."""
    waiting = text(
        "SELECT query FROM pg_stat_activity "
        "WHERE wait_event_type = 'Lock' AND datname = current_database()"
    )
    for _ in range(1000):
        async with engine.connect() as connection:
            found = list(await connection.scalars(waiting))
        if found or task.done():
            break
        await asyncio.sleep(0.01)
    assert not task.done()
    (statement,) = found
    return " ".join(statement.split())


def _at_the_program(statement: str) -> bool:
    return " FROM programs " in statement and statement.endswith("FOR UPDATE")


async def _approving(sessionmaker: Sessions, who: Lifter, proposal_id: int) -> Approved:
    async with sessionmaker.begin() as session:
        return await approve(session, who.id, proposal_id, None, NOW)


async def test_an_approval_beside_a_hand_edit_finds_the_program_changed(
    engine: AsyncEngine, sessionmaker: Sessions, alice: Lifter
) -> None:
    """The edit has written version 2 and not committed; the approval waits for it and then writes
    nothing over it."""
    proposal = await _proposal(sessionmaker, alice)
    tasks: list[asyncio.Task[Approved]] = []
    try:
        async with sessionmaker.begin() as session:
            await ProgramRepository(session, alice.id).change(
                alice.program, EDITED, source=ChangeSource.USER
            )
            tasks.append(asyncio.create_task(_approving(sessionmaker, alice, proposal)))
            statement = await _until_waiting(engine, tasks[0])
    finally:  # after the transaction above has ended, so the approval does not wait any more
        (answer,) = await asyncio.gather(*tasks, return_exceptions=True)
    assert _at_the_program(statement)
    assert isinstance(answer, HTTPException)
    assert (answer.status_code, answer.detail) == (409, "proposal_stale")
    assert await content_of(sessionmaker, alice) == (2, EDITED)
    assert await _statuses(sessionmaker, alice) == [("pending", 1)]


@pytest.mark.parametrize("auto_apply", [True, False], ids=["applying", "proposing"])
async def test_a_review_beside_a_hand_edit_runs_again(
    engine: AsyncEngine,
    sessionmaker: Sessions,
    integration_settings: Settings,
    alice: Lifter,
    auto_apply: bool,
) -> None:
    """The review read version 1 before the edit committed. It waits at the program row, writes
    nothing, and the next try works on version 2, which keeps the user's five sets."""
    ctx = _ctx(sessionmaker, integration_settings, auto_apply=auto_apply)
    tasks: list[asyncio.Task[str]] = []
    try:
        async with sessionmaker.begin() as session:
            await ProgramRepository(session, alice.id).change(
                alice.program, EDITED, source=ChangeSource.USER
            )
            tasks.append(asyncio.create_task(review_program(ctx, alice.id, SUNDAY)))
            statement = await _until_waiting(engine, tasks[0])
    finally:
        (answer,) = await asyncio.gather(*tasks, return_exceptions=True)
    assert _at_the_program(statement)
    assert isinstance(answer, Retry)
    assert await content_of(sessionmaker, alice) == (2, EDITED)
    assert await _statuses(sessionmaker, alice) == []

    assert await review_program(ctx, alice.id, SUNDAY) == "proposed"
    version, content = await content_of(sessionmaker, alice)
    assert content.days[1] == EDITED.days[1]
    assert version == (3 if auto_apply else 2)
    assert await _statuses(sessionmaker, alice) == (
        [("applied", 2), ("pending", 3)] if auto_apply else [("pending", 2)]
    )


async def test_an_approval_beside_a_hevy_writer_takes_its_turn(
    engine: AsyncEngine, sessionmaker: Sessions, alice: Lifter
) -> None:
    """A writer of the user's Hevy workouts holds the programs shared, then writes a workout and
    with it the user's version row (ADR 0038, ADR 0040), which the approval needs as well. Both
    commit."""
    proposal = await _proposal(sessionmaker, alice)
    tasks: list[asyncio.Task[Approved]] = []
    try:
        async with sessionmaker.begin() as session:
            await ProgramRepository(session, alice.id).hold_shared()
            tasks.append(asyncio.create_task(_approving(sessionmaker, alice, proposal)))
            statement = await _until_waiting(engine, tasks[0])
            workout = Workout(
                user_id=alice.id,
                client_id=uuid.uuid4(),
                started_at=NOW,
                program_day_id=alice.days[0],
                source=WorkoutSource.HEVY.value,
            )
            session.add(workout)
            await session.flush()
    finally:
        (answer,) = await asyncio.gather(*tasks, return_exceptions=True)
    assert _at_the_program(statement)
    assert isinstance(answer, Approved)
    assert answer.proposal.applied_version == 2
    async with sessionmaker() as session:
        assert await session.get(Workout, workout.id) is not None
    version, content = await content_of(sessionmaker, alice)
    assert (version, _sets(content)) == (2, [4, 3, 3])


def _sets(content: ProgramSnapshot) -> list[int]:
    return [e.sets for day in content.days for e in day.exercises]
