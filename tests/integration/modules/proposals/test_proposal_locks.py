"""P9.5, ADR 0045 ("Locks"): every transaction that writes proposals and a program takes the program
row first, then proposal rows, then the program's content, so that approvals, the weekly review, a
hand edit and the user's Hevy writers take turns at the program row and none overwrites another.

P9.6, ADR 0046: for a nutrition proposal the row of the nutrition profile has the program's place.
"""

import asyncio
import re
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from arq import Retry
from fastapi import HTTPException
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import delete, event, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.support.accounts import create_user
from tests.support.eaters import add_eater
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
from tests.support.llm import FakeAnthropic, drafts
from tests.support.proposals import (
    REASONS,
    SUNDAY,
    add_nutrition_proposal,
    add_proposal,
    protein_target,
    sets_change,
    volume_reason,
)
from tests.support.reviews import ID, ex, program
from trainsync.core.settings import Settings
from trainsync.integrations.anthropic.quota import DailyQuota
from trainsync.modules.auth.models import User, UserRole
from trainsync.modules.auth.repository import UserRepository
from trainsync.modules.auth.service import Principal
from trainsync.modules.nutrition.models import NutritionProfile
from trainsync.modules.nutrition.repository import NutritionRepository, ProfileValues
from trainsync.modules.proposals.approval import Approved, approve, reject
from trainsync.modules.proposals.changes import ProposedChange
from trainsync.modules.proposals.llm.draft import Drafted, draft
from trainsync.modules.proposals.models import Proposal
from trainsync.modules.proposals.nutrition import review as target_review
from trainsync.modules.proposals.nutrition.inputs import Missing, read_targets
from trainsync.modules.proposals.nutrition.targets import TargetReview
from trainsync.modules.proposals.repository import ProposalRepository
from trainsync.modules.proposals.tasks import (
    PROPOSALS_CTX_KEY,
    ProposalDeps,
    review_nutrition,
    review_program,
)
from trainsync.modules.stats.models import Goal, GoalKind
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
    all; and the write, for a draft that waits (P9.7), an applied proposal, one that waits and
    version 2."""
    ctx = _ctx(sessionmaker, integration_settings, auto_apply=True)
    with _transactions(engine) as made:
        assert await review_program(ctx, alice.id, SUNDAY) == "proposed"
    expiry, read, write = made
    assert (expiry, read) == (["write proposals"], [])
    assert write[:5] == ["lock programs", *["write proposals"] * 3, "lock programs"]
    assert set(write[5:]) == {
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


# ---------------------------------------------------------------- a draft (P9.7, ADR 0047)


@pytest.fixture
def drafting(
    sessionmaker: Sessions, integration_settings: Settings, redis: Redis, alice: Lifter
) -> Callable[[], Awaitable[Drafted]]:
    """A draft of a longer rest for Alice, asked for from the model and stored."""
    settings = integration_settings.model_copy(update={"anthropic_api_key": SecretStr("sk-test")})
    rest = {"type": "rest", "day": 0, "place": 0, "rest_seconds": 120}
    model = FakeAnthropic(drafts(rest)).model(settings)
    quota = DailyQuota(redis, 10, lambda: NOW, "drafts")
    who = Principal(alice.id, UserRole.USER, LOS_ANGELES.key)

    async def run() -> Drafted:
        return await draft(sessionmaker, settings, model, quota, who, "Longer rests", NOW)

    return run


def _refusal(answer: Drafted | BaseException) -> tuple[int, str]:
    assert isinstance(answer, HTTPException)
    return answer.status_code, answer.detail


async def test_a_draft_holds_the_user_then_the_program_and_writes_the_proposal_alone(
    engine: AsyncEngine, alice: Lifter, drafting: Callable[[], Awaitable[Drafted]]
) -> None:
    """Two transactions: the read, with no lock at all, which has ended before the model is asked;
    and the write, in the order of ADR 0045 behind the first lock of ADR 0046."""
    with _transactions(engine) as made:
        assert (await drafting()).outcome == "proposed"
    assert made == [[], ["lock users", "lock programs", "write proposals"]]


async def test_a_draft_beside_a_hand_edit_finds_the_program_changed(
    engine: AsyncEngine,
    sessionmaker: Sessions,
    alice: Lifter,
    drafting: Callable[[], Awaitable[Drafted]],
) -> None:
    """The edit has written version 2 and not committed when the model has answered."""
    tasks: list[asyncio.Task[Drafted]] = []
    try:
        async with sessionmaker.begin() as session:
            await ProgramRepository(session, alice.id).change(
                alice.program, EDITED, source=ChangeSource.USER
            )
            tasks.append(asyncio.create_task(_run(drafting)))
            statement = await _until_waiting(engine, tasks[0])
    finally:
        (answer,) = await asyncio.gather(*tasks, return_exceptions=True)
    assert _at_the_program(statement)
    assert _refusal(answer) == (409, "program_changed")
    assert await _statuses(sessionmaker, alice) == []


async def test_a_draft_beside_a_review_s_write_finds_its_proposal(
    engine: AsyncEngine,
    sessionmaker: Sessions,
    alice: Lifter,
    drafting: Callable[[], Awaitable[Drafted]],
) -> None:
    """The review has stored its proposal under the program's lock and not committed. The look that
    the draft took before the call saw nothing, and the unique index is never reached."""
    tasks: list[asyncio.Task[Drafted]] = []
    try:
        async with sessionmaker.begin() as session:
            await ProgramRepository(session, alice.id).locked(alice.program)
            await ProposalRepository(session, alice.id).add(
                alice.program,
                1,
                SUNDAY,
                [ProposedChange.model_validate(sets_change(SQUAT, 3, 4))],
                REASONS.validate_python([volume_reason()]),
            )
            tasks.append(asyncio.create_task(_run(drafting)))
            statement = await _until_waiting(engine, tasks[0])
    finally:
        (answer,) = await asyncio.gather(*tasks, return_exceptions=True)
    assert _at_the_program(statement)
    assert _refusal(answer) == (409, "proposal_pending")
    assert await _statuses(sessionmaker, alice) == [("pending", 1)]


async def test_of_two_drafts_at_once_one_is_stored(
    engine: AsyncEngine,
    sessionmaker: Sessions,
    alice: Lifter,
    drafting: Callable[[], Awaitable[Drafted]],
) -> None:
    """Both read, and both models answered, while the program was held: a button pressed twice."""
    tasks: list[asyncio.Task[Drafted]] = []
    try:
        async with sessionmaker.begin() as session:
            await ProgramRepository(session, alice.id).locked(alice.program)
            tasks += [asyncio.create_task(_run(drafting)) for _ in range(2)]
            await _until_locked(engine, 2)
    finally:
        answers = await asyncio.gather(*tasks, return_exceptions=True)
    [refused] = [a for a in answers if not isinstance(a, Drafted)]
    assert _refusal(refused) == (409, "proposal_pending")
    assert await _statuses(sessionmaker, alice) == [("pending", 1)]


async def test_a_draft_beside_the_account_s_deletion_writes_nothing(
    engine: AsyncEngine,
    sessionmaker: Sessions,
    alice: Lifter,
    drafting: Callable[[], Awaitable[Drafted]],
) -> None:
    """The purge has deleted the user and not committed; the draft waits at the user's row, so the
    two never hold one row each that the other needs."""
    tasks: list[asyncio.Task[Drafted]] = []
    try:
        async with sessionmaker.begin() as session:
            await session.execute(delete(User).where(User.id == alice.id))
            tasks.append(asyncio.create_task(_run(drafting)))
            statement = await _until_waiting(engine, tasks[0])
    finally:
        (answer,) = await asyncio.gather(*tasks, return_exceptions=True)
    assert " FROM users " in statement
    assert statement.endswith(" FOR KEY SHARE")
    assert _refusal(answer) == (409, "program_changed")


async def _run(drafting: Callable[[], Awaitable[Drafted]]) -> Drafted:
    return await drafting()


async def _until_locked(engine: AsyncEngine, count: int) -> None:
    """Until so many backends wait for a lock. A transaction sees one picture of who waits, so each
    look is a connection of its own. The bound only makes a hang fail."""
    waiting = text(
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE wait_event_type = 'Lock' AND datname = current_database()"
    )
    for _ in range(1000):
        async with engine.connect() as connection:
            if await connection.scalar(waiting) == count:
                return
        await asyncio.sleep(0.01)
    raise AssertionError("the writers do not wait")


# ---------------------------------------------------------------- a nutrition proposal

PROFILE = ProfileValues(
    sex="male",
    birth_year=1991,
    height_cm=Decimal("180.0"),
    activity_baseline="light",
    kcal_target=2400,
    protein_target_g=120,
)


@pytest.fixture
async def carol(sessionmaker: Sessions) -> tuple[int, int]:
    """A user with a nutrition profile and a weight goal, and her pending proposal of 130 g of
    protein for 120."""
    who = (await create_user(sessionmaker, "carol@example.com")).id
    async with sessionmaker.begin() as session:
        await NutritionRepository(session, who).put_profile(PROFILE, NOW)
        session.add(Goal(user_id=who, kind=GoalKind.WEIGHT.value, target=Decimal(75), active=True))
    return who, await add_nutrition_proposal(sessionmaker, who, [protein_target(before=120)])


async def _stored(sessionmaker: Sessions, who: int) -> tuple[int | None, str]:
    """The user's protein target and the status of the one proposal."""
    async with sessionmaker() as session:
        profile = await NutritionRepository(session, who).profile()
        assert profile is not None
        (status,) = await session.scalars(select(Proposal.status).where(Proposal.user_id == who))
        return profile.protein_target_g, status


async def _approving_targets(sessionmaker: Sessions, who: int, proposal: int) -> Approved:
    async with sessionmaker.begin() as session:
        return await approve(session, who, proposal, None, NOW)


async def test_an_approval_of_targets_locks_the_profile_then_the_proposal_then_writes(
    engine: AsyncEngine, sessionmaker: Sessions, carol: tuple[int, int]
) -> None:
    """The user's row comes first (A32): the purge of an account, whose cascades can reach the
    proposal before the profile, then waits for the approval and cannot meet it in a deadlock."""
    who, proposal = carol
    with _transactions(engine) as made:
        await _approving_targets(sessionmaker, who, proposal)
    assert made == [
        [
            "lock users",
            "lock nutrition_profile",
            "lock proposals",
            "write nutrition_profile",
            "write proposals",
        ]
    ]


async def test_an_approval_beside_a_saved_profile_finds_the_target_changed(
    engine: AsyncEngine, sessionmaker: Sessions, carol: tuple[int, int]
) -> None:
    """`PUT /v1/nutrition/profile` has written 140 g and not committed; the approval waits for it
    and then writes nothing over it."""
    who, proposal = carol
    tasks: list[asyncio.Task[Approved]] = []
    try:
        async with sessionmaker.begin() as session:
            typed = replace(PROFILE, protein_target_g=140)
            await NutritionRepository(session, who).put_profile(typed, NOW)
            tasks.append(asyncio.create_task(_approving_targets(sessionmaker, who, proposal)))
            statement = await _until_waiting(engine, tasks[0])
    finally:
        (answer,) = await asyncio.gather(*tasks, return_exceptions=True)
    assert " FROM nutrition_profile " in statement
    assert statement.endswith(" FOR UPDATE")
    assert isinstance(answer, HTTPException)
    assert (answer.status_code, answer.detail) == (409, "proposal_stale")
    assert await _stored(sessionmaker, who) == (140, "pending")


@pytest.mark.parametrize(
    ("first", "protein", "status", "waits_at"),
    [
        pytest.param("approve", 130, "approved", "nutrition_profile", id="another approval"),
        pytest.param("reject", 120, "rejected", "proposals", id="a rejection"),
    ],
)
async def test_an_approval_of_targets_beside_another_decision_writes_nothing(
    first: str,
    protein: int,
    status: str,
    waits_at: str,
    engine: AsyncEngine,
    sessionmaker: Sessions,
    carol: tuple[int, int],
) -> None:
    """The first has decided and not committed; the second read the proposal as pending, waits, and
    reads it again under its lock."""
    who, proposal = carol
    tasks: list[asyncio.Task[Approved]] = []
    try:
        async with sessionmaker.begin() as session:
            if first == "approve":
                await approve(session, who, proposal, None, NOW)
            else:
                await reject(session, who, proposal, None, NOW)
            await session.flush()
            tasks.append(asyncio.create_task(_approving_targets(sessionmaker, who, proposal)))
            statement = await _until_waiting(engine, tasks[0])
    finally:
        (answer,) = await asyncio.gather(*tasks, return_exceptions=True)
    assert f" FROM {waits_at} " in statement
    assert isinstance(answer, HTTPException)
    assert (answer.status_code, answer.detail) == (409, "proposal_decided")
    assert await _stored(sessionmaker, who) == (protein, status)


async def test_an_approval_of_targets_beside_the_account_s_deletion_finds_nothing(
    engine: AsyncEngine, sessionmaker: Sessions, carol: tuple[int, int]
) -> None:
    """The purge has deleted the user and not committed; the approval waits at the user's row."""
    who, proposal = carol
    tasks: list[asyncio.Task[Approved]] = []
    try:
        async with sessionmaker.begin() as session:
            await session.execute(delete(User).where(User.id == who))
            tasks.append(asyncio.create_task(_approving_targets(sessionmaker, who, proposal)))
            statement = await _until_waiting(engine, tasks[0])
    finally:
        (answer,) = await asyncio.gather(*tasks, return_exceptions=True)
    assert " FROM users " in statement
    assert statement.endswith(" FOR KEY SHARE")
    assert isinstance(answer, HTTPException)
    assert (answer.status_code, answer.detail) == (404, "proposal not found")


async def test_an_approval_of_targets_after_the_account_s_deletion_finds_nothing(
    sessionmaker: Sessions, carol: tuple[int, int]
) -> None:
    """Deleted, and not purged yet (ADR 0037)."""
    who, proposal = carol
    async with sessionmaker.begin() as session:
        await UserRepository(session).mark_deleted(who, NOW)
    with pytest.raises(HTTPException, match="proposal not found"):
        await _approving_targets(sessionmaker, who, proposal)
    assert await _stored(sessionmaker, who) == (120, "pending")


# ---------------------------------------------------------------- the review of the targets

DAYS = range(-20, 22)  # six weeks of log and weights, up to the day before the Sunday
BOTH_ASKED = [("expired", [(120, 130)]), ("pending", [(2400, 2250), (120, 130)])]


@pytest.fixture
async def erin(sessionmaker: Sessions) -> tuple[int, int]:
    """2500 kcal a day at 80 kg, a target of 2400 and a goal of 75 kg: one step is 2250; and 130 g
    of protein for 120, as in last Sunday's proposal, which still waits."""
    eater = await add_eater(
        sessionmaker,
        "erin@example.com",
        LOS_ANGELES,  # where `NOW` is still the Sunday evening
        NutritionProfile(
            sex="male",
            birth_year=1991,
            height_cm=Decimal("180.0"),
            activity_baseline="light",
            kcal_target=2400,
            protein_target_g=120,
        ),
        dict.fromkeys(DAYS, 2500),
        dict.fromkeys(DAYS, 80.0),
        Goal(
            kind=GoalKind.WEIGHT.value,
            target=Decimal(75),
            active=True,
            created_at=datetime(2026, 11, 20, tzinfo=UTC),
        ),
    )
    last_week = await add_nutrition_proposal(
        sessionmaker, eater.id, [protein_target(before=120)], review_date=SUNDAY - timedelta(7)
    )
    return eater.id, last_week


async def _found(
    sessionmaker: Sessions, who: int
) -> list[tuple[str, list[tuple[int | None, int]]]]:
    """Each nutrition proposal of the user's: its status, and its changes from and to."""
    async with sessionmaker() as session:
        rows = await session.scalars(
            select(Proposal).where(Proposal.user_id == who).order_by(Proposal.id)
        )
        return [
            (row.status, [(e["change"]["before"], e["change"]["after"]) for e in row.payload])
            for row in rows
        ]


async def test_a_review_of_targets_holds_the_user_and_the_profile_then_writes_the_proposals(
    engine: AsyncEngine,
    sessionmaker: Sessions,
    integration_settings: Settings,
    erin: tuple[int, int],
) -> None:
    """One transaction, its locks in the order of an approval. The user's row comes first, so that
    the purge of the account waits for the run and cannot meet it in a deadlock (A12)."""
    ctx = _ctx(sessionmaker, integration_settings, auto_apply=True)
    with _transactions(engine) as made:
        assert await review_nutrition(ctx, erin[0], SUNDAY) == "proposed"
    assert made == [
        ["lock users", "lock nutrition_profile", "write proposals", "write proposals"],
    ]


async def test_a_review_of_targets_beside_a_saved_profile_reads_the_new_target(
    engine: AsyncEngine,
    sessionmaker: Sessions,
    integration_settings: Settings,
    erin: tuple[int, int],
) -> None:
    """`PUT /v1/nutrition/profile` has written 2600 and not committed; the review waits for it, so
    its proposal replaces the target that is there."""
    who, _ = erin
    ctx = _ctx(sessionmaker, integration_settings, auto_apply=False)
    tasks: list[asyncio.Task[str]] = []
    try:
        async with sessionmaker.begin() as session:
            typed = replace(PROFILE, kcal_target=2600, protein_target_g=130)
            await NutritionRepository(session, who).put_profile(typed, NOW)
            tasks.append(asyncio.create_task(review_nutrition(ctx, who, SUNDAY)))
            statement = await _until_waiting(engine, tasks[0])
    finally:
        (outcome,) = await asyncio.gather(*tasks, return_exceptions=True)
    assert " FROM nutrition_profile " in statement
    assert statement.endswith(" FOR UPDATE")
    assert outcome == "proposed"
    assert await _found(sessionmaker, who) == [
        ("expired", [(120, 130)]),
        ("pending", [(2600, 2450)]),
    ]


async def test_a_review_of_targets_beside_an_approval_waits_for_it(
    engine: AsyncEngine,
    sessionmaker: Sessions,
    integration_settings: Settings,
    erin: tuple[int, int],
) -> None:
    """The user says yes to last Sunday's while this Sunday's review starts: what was approved does
    not expire, and is not asked again."""
    who, last_week = erin
    ctx = _ctx(sessionmaker, integration_settings, auto_apply=False)
    tasks: list[asyncio.Task[str]] = []
    try:
        async with sessionmaker.begin() as session:
            await approve(session, who, last_week, None, NOW)
            await session.flush()
            tasks.append(asyncio.create_task(review_nutrition(ctx, who, SUNDAY)))
            statement = await _until_waiting(engine, tasks[0])
    finally:
        (outcome,) = await asyncio.gather(*tasks, return_exceptions=True)
    assert " FROM nutrition_profile " in statement
    assert outcome == "proposed"
    assert await _found(sessionmaker, who) == [
        ("approved", [(120, 130)]),
        ("pending", [(2400, 2250)]),
    ]


def _beside_the_read(
    monkeypatch: pytest.MonkeyPatch, engine: AsyncEngine, start: Callable[[], asyncio.Task[Any]]
) -> list[str]:
    """Starts another transaction inside the review's, between its locks and its write, and goes on
    once that one waits; the statement it waits in is added to the list."""
    waits: list[str] = []

    async def read(*args: Any) -> TargetReview | Missing:
        if not waits:
            waits.append("")  # the one started may come here too
            waits[0] = await _until_waiting(engine, start())
        return await read_targets(*args)

    monkeypatch.setattr(target_review, "read_targets", read)
    return waits


async def test_an_approval_beside_a_review_finds_its_proposal_expired(
    engine: AsyncEngine,
    sessionmaker: Sessions,
    integration_settings: Settings,
    erin: tuple[int, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The review has expired last Sunday's and not committed; the yes to that one waits, and then
    writes no target."""
    who, last_week = erin
    tasks: list[asyncio.Task[Approved]] = []

    def start() -> asyncio.Task[Approved]:
        tasks.append(asyncio.create_task(_approving_targets(sessionmaker, who, last_week)))
        return tasks[0]

    waits = _beside_the_read(monkeypatch, engine, start)
    try:
        ctx = _ctx(sessionmaker, integration_settings, auto_apply=False)
        assert await review_nutrition(ctx, who, SUNDAY) == "proposed"
    finally:
        (answer,) = await asyncio.gather(*tasks, return_exceptions=True)
    assert " FROM nutrition_profile " in waits[0]
    assert isinstance(answer, HTTPException)
    assert (answer.status_code, answer.detail) == (409, "proposal_decided")
    assert await _found(sessionmaker, who) == BOTH_ASKED
    async with sessionmaker() as session:
        profile = await NutritionRepository(session, who).profile()
    assert profile is not None
    assert (profile.kcal_target, profile.protein_target_g) == (2400, 120)


async def test_two_reviews_of_the_same_targets_take_turns(
    engine: AsyncEngine,
    sessionmaker: Sessions,
    integration_settings: Settings,
    erin: tuple[int, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    who, _ = erin
    ctx = _ctx(sessionmaker, integration_settings, auto_apply=False)
    tasks: list[asyncio.Task[str]] = []

    def start() -> asyncio.Task[str]:
        tasks.append(asyncio.create_task(review_nutrition(ctx, who, SUNDAY)))
        return tasks[0]

    waits = _beside_the_read(monkeypatch, engine, start)
    try:
        assert await review_nutrition(ctx, who, SUNDAY) == "proposed"
    finally:
        (second,) = await asyncio.gather(*tasks, return_exceptions=True)
    assert " FROM nutrition_profile " in waits[0]
    assert second == "already_reviewed"
    assert await _found(sessionmaker, who) == BOTH_ASKED


async def test_a_review_of_targets_beside_the_account_s_deletion_writes_nothing(
    engine: AsyncEngine,
    sessionmaker: Sessions,
    integration_settings: Settings,
    erin: tuple[int, int],
) -> None:
    """The purge has deleted the user and not committed; the review waits at the user's row."""
    who, _ = erin
    ctx = _ctx(sessionmaker, integration_settings, auto_apply=False)
    tasks: list[asyncio.Task[str]] = []
    try:
        async with sessionmaker.begin() as session:
            await session.execute(delete(User).where(User.id == who))
            tasks.append(asyncio.create_task(review_nutrition(ctx, who, SUNDAY)))
            statement = await _until_waiting(engine, tasks[0])
    finally:
        (outcome,) = await asyncio.gather(*tasks, return_exceptions=True)
    assert " FROM users " in statement
    assert statement.endswith(" FOR KEY SHARE")
    assert outcome == "no_user"


async def test_the_locked_profile_is_the_user_s_own_as_it_is_now(
    sessionmaker: Sessions, carol: tuple[int, int]
) -> None:
    """Also in a session that has read it before; and targets are written to that one alone."""
    who, _ = carol
    other = (await create_user(sessionmaker, "dave@example.com")).id
    async with sessionmaker.begin() as session:
        typed = replace(PROFILE, kcal_target=2100, protein_target_g=90)
        await NutritionRepository(session, other).put_profile(typed, NOW)
    async with sessionmaker() as session:
        read = await NutritionRepository(session, other).profile()
        assert read is not None
        async with sessionmaker.begin() as beside:
            await NutritionRepository(beside, other).set_targets(NOW, protein_target_g=95)
        locked = await NutritionRepository(session, other).locked_profile()
    assert locked is not None
    assert (locked.user_id, locked.kcal_target, locked.protein_target_g) == (other, 2100, 95)
    assert await _stored(sessionmaker, who) == (120, "pending")
