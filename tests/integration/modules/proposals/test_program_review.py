"""P9.5, ADR 0045: the weekly review of one user, as the worker's job runs it: what it proposes,
what it expires, what it applies itself, and what makes it do nothing or run again.

Two users throughout (ADR 0035): Bob trained as Alice did, has a proposal of his own that waits,
and whatever the review of Alice does leaves his rows as they were. Alice lives in Los Angeles; the
job runs at ten past midnight there, on Monday, and still reviews Sunday 13 December 2026.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from arq import Retry
from arq.worker import Worker
from sqlalchemy import delete, select, update
from structlog.testing import capture_logs

from tests.support.hevy_links import NoQueue
from tests.support.lifters import (
    BENCH,
    SQUAT,
    Lifter,
    Sessions,
    add_lifter,
    add_program,
    add_rows,
    content_of,
    train,
)
from tests.support.proposals import SUNDAY, add_proposal, sets_change, volume_reason
from tests.support.reviews import ID, ex, program
from trainsync.core.jobs import ArqJobQueue, create_arq_redis, redis_settings
from trainsync.core.settings import Settings
from trainsync.entrypoints.worker.settings import WorkerSettings
from trainsync.modules.auth.models import User
from trainsync.modules.auth.repository import UserRepository
from trainsync.modules.proposals import review as review_module
from trainsync.modules.proposals.apply import apply
from trainsync.modules.proposals.approval import approve
from trainsync.modules.proposals.changes import stored_changes, stored_reasons
from trainsync.modules.proposals.inputs import read_review
from trainsync.modules.proposals.models import Proposal, ProposalStatus
from trainsync.modules.proposals.rules.values import Review
from trainsync.modules.proposals.tasks import PROPOSALS_CTX_KEY, ProposalDeps, review_program
from trainsync.modules.training.models import ChangeSource, Program, ProgramVersion
from trainsync.modules.training.program_diff import diff
from trainsync.modules.training.program_snapshot import ProgramSnapshot
from trainsync.modules.training.repository import ProgramRepository
from trainsync.modules.users.models import UserSettings

LOS_ANGELES, TOKYO = ZoneInfo("America/Los_Angeles"), ZoneInfo("Asia/Tokyo")
NOW = datetime(2026, 12, 14, 8, 10, tzinfo=UTC)
LAST_SUNDAY = SUNDAY - timedelta(weeks=1)
PRESS = ID["overhead-press"]


@pytest.fixture
async def alice(sessionmaker: Sessions) -> Lifter:
    return await add_lifter(sessionmaker, "alice@example.com", LOS_ANGELES)


@pytest.fixture
async def bob(sessionmaker: Sessions) -> Lifter:
    return await add_lifter(sessionmaker, "bob@example.com", TOKYO)


def _ctx(
    sessionmaker: Sessions, settings: Settings, queue: Any = None, *, auto_apply: bool = False
) -> dict[str, Any]:
    """The worker's ctx; `auto_apply` is the deployment's `AUTO_APPLY_MINOR`. Nothing may be queued
    unless a queue is given."""
    settings = settings.model_copy(update={"auto_apply_minor": auto_apply})
    deps = ProposalDeps(sessionmaker, settings, lambda: NOW, queue or NoQueue())
    return {PROPOSALS_CTX_KEY: deps}


def _evening(who: Lifter, day: int) -> datetime:
    return datetime.combine(date(2026, 12, day), time(19), who.zone)


async def _stall(sessionmaker: Sessions, who: Lifter, days: tuple[int, ...] = (7, 9, 11)) -> None:
    """Bench press, the second day's 5 x 5: 80 kg three times without a gain. 4 x 8 at 72.50
    (the numbers of `test_rules_exercises.py`)."""
    for day, last in zip(days, (5, 5, 4), strict=False):
        at = _evening(who, day)
        await train(sessionmaker, who, at, BENCH, 80, 5, 5, 5, 5, last, day_id=who.days[1])


async def _waiting(
    sessionmaker: Sessions, who: Lifter, program_id: int, sunday: date = LAST_SUNDAY
) -> int:
    return await add_proposal(
        sessionmaker,
        who.id,
        program_id,
        [sets_change(SQUAT, 3, 4)],
        [volume_reason()],
        review_date=sunday,
    )


async def _proposals(sessionmaker: Sessions, who: Lifter) -> list[Proposal]:
    async with sessionmaker() as session:
        rows = await session.scalars(
            select(Proposal).where(Proposal.user_id == who.id).order_by(Proposal.id)
        )
        return list(rows)


async def _versions(sessionmaker: Sessions, who: Lifter) -> list[tuple[int, str, str | None]]:
    async with sessionmaker() as session:
        rows = await session.execute(
            select(ProgramVersion.version, ProgramVersion.change_source, ProgramVersion.reason)
            .where(ProgramVersion.program_id == who.program)
            .order_by(ProgramVersion.version)
        )
        return [(number, source, reason) for number, source, reason in rows]


async def _state(sessionmaker: Sessions, who: Lifter) -> object:
    """The user's proposals, column by column, and their active program."""
    rows = [
        {column.name: getattr(row, column.name) for column in Proposal.__table__.columns}
        for row in await _proposals(sessionmaker, who)
    ]
    return rows, await content_of(sessionmaker, who), await _versions(sessionmaker, who)


def _kinds(row: Proposal) -> list[str]:
    return [change.change.type for change in stored_changes(row.payload)]


# ---------------------------------------------------------------- what a review leaves


async def test_a_review_makes_one_pending_proposal(
    sessionmaker: Sessions, integration_settings: Settings, alice: Lifter, bob: Lifter
) -> None:
    """Last Sunday's proposal of the program expires and makes room for this one. The log line
    holds ids and counts: no weight, no reps, no change."""
    for who in (alice, bob):
        await _stall(sessionmaker, who)
    last_week = await _waiting(sessionmaker, alice, alice.program)
    await _waiting(sessionmaker, bob, bob.program)
    bobs = await _state(sessionmaker, bob)
    before = await content_of(sessionmaker, alice)

    ctx = _ctx(sessionmaker, integration_settings)
    with capture_logs() as logs:
        assert await review_program(ctx, alice.id, SUNDAY) == "proposed"

    expired, made = await _proposals(sessionmaker, alice)
    assert (expired.id, expired.status, expired.decided_at) == (last_week, "expired", NOW)
    assert (made.status, made.kind, made.source) == ("pending", "program", "rules")
    assert (made.program_id, made.base_version, made.review_date) == (alice.program, 1, SUNDAY)
    assert (made.decided_at, made.applied_version, made.applied_changes) == (None, None, None)
    assert _kinds(made) == ["sets_changed", "reps_changed", "weight_changed"]
    assert [reason.rule for reason in stored_reasons(made.reasons)] == ["stalled_lift"]
    assert await content_of(sessionmaker, alice) == before
    assert await _state(sessionmaker, bob) == bobs
    assert logs == [
        {
            "event": "program_review",
            "log_level": "info",
            "user_id": alice.id,
            "program_id": alice.program,
            "review_date": "2026-12-13",
            "outcome": "proposed",
            "proposal_id": made.id,
            "rules": ["stalled_lift"],
            "pending_changes": 3,
            "applied_changes": 0,
            "applied_version": None,
            "expired": 1,
        }
    ]


async def test_older_pending_proposals_expire(
    sessionmaker: Sessions, integration_settings: Settings, alice: Lifter, bob: Lifter
) -> None:
    """Of every program of the user's, also when no rule fires. What was decided stays as it is,
    and so does what waits from this Sunday: for a program that was the active one at 20:37."""
    async with sessionmaker.begin() as session:
        older, _ = await add_program(session, alice.id, program([ex(SQUAT, 1, 1, 1)]), active=False)
        this_evening, _ = await add_program(
            session, alice.id, program([ex(SQUAT, 1, 1, 1)]), active=False
        )
    rejected = await _waiting(sessionmaker, alice, alice.program)
    earlier = datetime(2026, 12, 7, 9, tzinfo=UTC)
    async with sessionmaker.begin() as session:
        await session.execute(
            update(Proposal)
            .where(Proposal.id == rejected)
            .values(status="rejected", decided_at=earlier)
        )
    active = await _waiting(sessionmaker, alice, alice.program)
    inactive = await _waiting(sessionmaker, alice, older, LAST_SUNDAY - timedelta(weeks=2))
    waits = await _waiting(sessionmaker, alice, this_evening, SUNDAY)
    await _waiting(sessionmaker, bob, bob.program)
    bobs = await _state(sessionmaker, bob)

    ctx = _ctx(sessionmaker, integration_settings)
    with capture_logs() as logs:
        assert await review_program(ctx, alice.id, SUNDAY) == "nothing"
    assert [(p.id, p.status, p.decided_at) for p in await _proposals(sessionmaker, alice)] == [
        (rejected, "rejected", earlier),
        (active, "expired", NOW),
        (inactive, "expired", NOW),
        (waits, "pending", None),
    ]
    assert await _state(sessionmaker, bob) == bobs
    assert [(line["expired"], line["program_id"], line["rules"]) for line in logs] == [
        (2, alice.program, [])
    ]


async def test_without_an_active_program_what_waits_expires(
    sessionmaker: Sessions, integration_settings: Settings, alice: Lifter, bob: Lifter
) -> None:
    await _stall(sessionmaker, alice)
    await _waiting(sessionmaker, alice, alice.program)
    async with sessionmaker.begin() as session:
        await session.execute(
            update(Program).where(Program.user_id == alice.id).values(active=False)
        )
    ctx = _ctx(sessionmaker, integration_settings)
    with capture_logs() as logs:
        assert await review_program(ctx, alice.id, SUNDAY) == "no_program"
    assert [p.status for p in await _proposals(sessionmaker, alice)] == ["expired"]
    assert [(line["outcome"], line["expired"], line["program_id"]) for line in logs] == [
        ("no_program", 1, None)
    ]


# ---------------------------------------------------------------- once a week


@pytest.mark.parametrize("status", list(ProposalStatus))
async def test_a_program_with_a_proposal_of_this_sunday_was_reviewed(
    sessionmaker: Sessions,
    integration_settings: Settings,
    alice: Lifter,
    bob: Lifter,
    status: ProposalStatus,
) -> None:
    """Whatever became of it: approved or rejected within the hour, or applied by the review itself.
    The stalled lift is still there to be proposed."""
    await _stall(sessionmaker, alice)
    proposal = await _waiting(sessionmaker, alice, alice.program, SUNDAY)
    went_in = status in (ProposalStatus.APPROVED, ProposalStatus.APPLIED)
    async with sessionmaker.begin() as session:
        await session.execute(
            update(Proposal)
            .where(Proposal.id == proposal)
            .values(
                status=status.value,
                decided_at=None if status is ProposalStatus.PENDING else NOW,
                applied_version=2 if went_in else None,
                applied_changes=[0] if went_in else None,
            )
        )
    before = await _state(sessionmaker, alice)
    ctx = _ctx(sessionmaker, integration_settings)
    assert await review_program(ctx, alice.id, SUNDAY) == "already_reviewed"
    assert await _state(sessionmaker, alice) == before


async def test_another_user_s_proposal_is_no_review_of_this_one(
    sessionmaker: Sessions, integration_settings: Settings, alice: Lifter, bob: Lifter
) -> None:
    await _stall(sessionmaker, alice)
    await _waiting(sessionmaker, bob, bob.program, SUNDAY)
    ctx = _ctx(sessionmaker, integration_settings)
    assert await review_program(ctx, alice.id, SUNDAY) == "proposed"


async def test_a_second_run_proposes_nothing_more(
    sessionmaker: Sessions, integration_settings: Settings, alice: Lifter, bob: Lifter
) -> None:
    """The first run of the evening found two sessions and nothing to say; the third was logged on
    Sunday before the next one, and after that one the evening is done."""
    ctx = _ctx(sessionmaker, integration_settings)
    await _stall(sessionmaker, alice, (9, 11))
    assert await review_program(ctx, alice.id, SUNDAY) == "nothing"
    at = _evening(alice, 13)
    await train(sessionmaker, alice, at, BENCH, 80, 5, 5, 5, 5, 4, day_id=alice.days[1])
    assert await review_program(ctx, alice.id, SUNDAY) == "proposed"
    before = await _state(sessionmaker, alice)
    assert await review_program(ctx, alice.id, SUNDAY) == "already_reviewed"
    assert await _state(sessionmaker, alice) == before


# ---------------------------------------------------------------- what moves during a run

Move = Callable[[Sessions, Lifter], Awaitable[None]]


async def _edited(sessionmaker: Sessions, who: Lifter) -> None:
    """The user gives the squat a fourth set."""
    _, content = await content_of(sessionmaker, who)
    squats, benches = (list(day.exercises) for day in content.days)
    four = program([squats[0].model_copy(update={"sets": 4})], benches)
    async with sessionmaker.begin() as session:
        await ProgramRepository(session, who.id).change(who.program, four, source=ChangeSource.USER)


async def _deleted(sessionmaker: Sessions, who: Lifter) -> None:
    async with sessionmaker.begin() as session:
        await session.execute(delete(Program).where(Program.id == who.program))


async def _switched(sessionmaker: Sessions, who: Lifter) -> None:
    """The user goes back to the older program."""
    async with sessionmaker.begin() as session:
        older = await session.scalar(
            select(Program.id).where(Program.user_id == who.id, ~Program.active)
        )
        assert older is not None
        await ProgramRepository(session, who.id).activate(older)


def _after_the_read(monkeypatch: pytest.MonkeyPatch, move: Callable[[], Awaitable[None]]) -> None:
    """Commits `move` between a run's read and its write, the first time."""
    moved = False

    async def read_then_move(*args: Any) -> Review | None:
        nonlocal moved
        made = await read_review(*args)
        if not moved:
            moved = True
            await move()
        return made

    monkeypatch.setattr(review_module, "read_review", read_then_move)


@pytest.mark.parametrize(
    ("move", "next_outcome", "base"),
    [
        pytest.param(_edited, "proposed", 2, id="edited"),
        pytest.param(_deleted, "no_program", None, id="deleted"),
        # The older program is a single of one exercise: no rule has anything to say.
        pytest.param(_switched, "nothing", None, id="another one activated"),
    ],
)
async def test_a_program_that_moves_during_the_run_is_reviewed_again(
    sessionmaker: Sessions,
    integration_settings: Settings,
    alice: Lifter,
    bob: Lifter,
    monkeypatch: pytest.MonkeyPatch,
    move: Move,
    next_outcome: str,
    base: int | None,
) -> None:
    """Nothing is proposed on what was read; the job goes again in 5 seconds and reads anew."""
    await _stall(sessionmaker, alice)
    _after_the_read(monkeypatch, lambda: move(sessionmaker, alice))
    ctx = _ctx(sessionmaker, integration_settings)
    with capture_logs() as logs, pytest.raises(Retry) as again:
        await review_program(ctx, alice.id, SUNDAY)
    assert again.value.defer_score == 5000
    assert logs == [{"event": "program_review_rerun", "log_level": "info", "user_id": alice.id}]
    assert await _proposals(sessionmaker, alice) == []

    assert await review_program(ctx, alice.id, SUNDAY) == next_outcome
    assert [p.base_version for p in await _proposals(sessionmaker, alice)] == (
        [] if base is None else [base]
    )


async def _account_deleted(sessionmaker: Sessions, who: Lifter) -> None:
    async with sessionmaker.begin() as session:
        await UserRepository(session).mark_deleted(who.id, NOW)


async def _account_purged(sessionmaker: Sessions, who: Lifter) -> None:
    async with sessionmaker.begin() as session:
        await session.execute(delete(User).where(User.id == who.id))


async def test_a_deleted_account_gets_no_review(
    sessionmaker: Sessions, integration_settings: Settings, alice: Lifter, bob: Lifter
) -> None:
    """Deleted after the cron queued the job (A16): not even what waits is written to."""
    await _stall(sessionmaker, alice)
    await _waiting(sessionmaker, alice, alice.program)
    before = await _state(sessionmaker, alice)
    await _account_deleted(sessionmaker, alice)
    ctx = _ctx(sessionmaker, integration_settings, auto_apply=True)
    assert await review_program(ctx, alice.id, SUNDAY) == "no_user"
    assert await _state(sessionmaker, alice) == before

    await _account_purged(sessionmaker, alice)
    assert await review_program(ctx, alice.id, SUNDAY) == "no_user"


@pytest.mark.parametrize("gone", [_account_deleted, _account_purged], ids=["deleted", "purged"])
async def test_an_account_deleted_during_the_run_gets_no_proposal(
    sessionmaker: Sessions,
    integration_settings: Settings,
    alice: Lifter,
    bob: Lifter,
    monkeypatch: pytest.MonkeyPatch,
    gone: Move,
) -> None:
    await _stall(sessionmaker, alice)
    _after_the_read(monkeypatch, lambda: gone(sessionmaker, alice))
    ctx = _ctx(sessionmaker, integration_settings)
    assert await review_program(ctx, alice.id, SUNDAY) == "no_user"
    assert await _proposals(sessionmaker, alice) == []


# ---------------------------------------------------------------- what it applies itself

THREE_LIFTS = program([ex(SQUAT, 3, 5, 8, 80)], [ex(PRESS, 3, 8, 10, 90), ex(BENCH, 4, 3, 5, 60)])


async def _strong(
    sessionmaker: Sessions,
    email: str,
    chosen: bool | None,
    content: ProgramSnapshot = THREE_LIFTS,
) -> Lifter:
    """Overhead press 3 x 8-10: 100 kg for 12 and more twice, so 105 kg, 5 % more than was last
    lifted: the one change here that is minor. `chosen`: the user's `auto_apply_minor`."""
    who = await add_lifter(sessionmaker, email, LOS_ANGELES, content=content)
    if chosen is not None:
        await add_rows(sessionmaker, UserSettings(user_id=who.id, auto_apply_minor=chosen))
    for day, first in ((8, 12), (10, 13)):
        at = _evening(who, day)
        await train(sessionmaker, who, at, PRESS, 100, first, 12, 12, day_id=who.days[1])
    return who


async def _hard(sessionmaker: Sessions, who: Lifter) -> None:
    """The squat missed its minimum twice: a set less and 90 kg. The bench press, 4 x 3-5, had a
    first set of 9 at 80 kg three times: a set less, 6-8 reps and still 80 kg, which is minor
    beside two changes that are not."""
    for day in (7, 9):
        await train(sessionmaker, who, _evening(who, day), SQUAT, 100, 5, 5, 4, day_id=who.days[0])
    for day in (8, 10, 12):
        at = _evening(who, day) + timedelta(hours=2)
        await train(sessionmaker, who, at, BENCH, 80, 9, 4, 4, 4, day_id=who.days[1])


async def test_with_auto_apply_off_nothing_is_applied(
    sessionmaker: Sessions, integration_settings: Settings, bob: Lifter
) -> None:
    """The default of every user."""
    alice = await _strong(sessionmaker, "alice@example.com", None)
    ctx = _ctx(sessionmaker, integration_settings)
    assert await review_program(ctx, alice.id, SUNDAY) == "proposed"
    (made,) = await _proposals(sessionmaker, alice)
    assert (made.status, made.base_version) == ("pending", 1)
    assert [change.minor for change in stored_changes(made.payload)] == [True]
    assert await content_of(sessionmaker, alice) == (1, THREE_LIFTS)


async def test_with_auto_apply_on_only_minor_firings_are_applied(
    sessionmaker: Sessions, integration_settings: Settings
) -> None:
    """The press goes up at once, as the engine's version 2. The deload and the stall, one of whose
    changes is minor by itself, wait for the user on that version (A35), so that the approval
    finds them up to date. Bob, who chose the same, is not reviewed."""
    alice = await _strong(sessionmaker, "alice@example.com", True)
    bob = await _strong(sessionmaker, "bob@example.com", True)
    for who in (alice, bob):
        await _hard(sessionmaker, who)
    bobs = await _state(sessionmaker, bob)

    ctx = _ctx(sessionmaker, integration_settings)
    with capture_logs() as logs:
        assert await review_program(ctx, alice.id, SUNDAY) == "proposed"

    applied, waits = await _proposals(sessionmaker, alice)
    heavier = program([ex(SQUAT, 3, 5, 8, 80)], [ex(PRESS, 3, 8, 10, 105), ex(BENCH, 4, 3, 5, 60)])
    assert await content_of(sessionmaker, alice) == (2, heavier)
    assert await _versions(sessionmaker, alice) == [
        (1, "user", None),
        (2, "engine", "overperformance"),
    ]
    assert (applied.status, applied.decided_at, applied.review_date) == ("applied", NOW, SUNDAY)
    assert (applied.base_version, applied.applied_version, applied.applied_changes) == (1, 2, [0])
    assert [c.change for c in stored_changes(applied.payload)] == diff(THREE_LIFTS, heavier)
    assert [r.rule for r in stored_reasons(applied.reasons)] == ["overperformance"]

    assert (waits.status, waits.base_version, waits.review_date) == ("pending", 2, SUNDAY)
    assert [r.rule for r in stored_reasons(waits.reasons)] == ["deload", "stalled_lift"]
    asked = stored_changes(waits.payload)
    assert [(c.change.type, c.reason, c.minor) for c in asked] == [
        ("sets_changed", 0, False),
        ("weight_changed", 0, False),
        ("sets_changed", 1, False),
        ("reps_changed", 1, False),
        ("weight_changed", 1, True),
    ]
    assert logs == [
        {
            "event": "program_review",
            "log_level": "info",
            "user_id": alice.id,
            "program_id": alice.program,
            "review_date": "2026-12-13",
            "outcome": "proposed",
            "proposal_id": waits.id,
            "rules": ["deload", "stalled_lift", "overperformance"],
            "pending_changes": 5,
            "applied_changes": 1,
            "applied_version": 2,
            "expired": 0,
        }
    ]
    assert await _state(sessionmaker, bob) == bobs

    async with sessionmaker.begin() as session:
        await approve(session, alice.id, waits.id, None, NOW)
    assert await content_of(sessionmaker, alice) == (
        3,
        apply(heavier, [change.change for change in asked]),
    )


async def test_when_every_change_is_minor_nothing_waits(
    sessionmaker: Sessions, integration_settings: Settings, bob: Lifter
) -> None:
    """The bench press, 4 x 3-5, goes from 100 to 105 kg as the press does: one version for both,
    with the rule once in its reason. The second run of the evening finds the week reviewed, though
    nothing is pending."""
    alice = await _strong(sessionmaker, "alice@example.com", True)
    for day in (8, 10):
        at = _evening(alice, day) + timedelta(hours=2)
        await train(sessionmaker, alice, at, BENCH, 100, 7, 7, 7, 7, day_id=alice.days[1])
    ctx = _ctx(sessionmaker, integration_settings)
    with capture_logs() as logs:
        assert await review_program(ctx, alice.id, SUNDAY) == "applied"
    (applied,) = await _proposals(sessionmaker, alice)
    assert (applied.status, applied.applied_changes) == ("applied", [0, 1])
    assert await _versions(sessionmaker, alice) == [
        (1, "user", None),
        (2, "engine", "overperformance"),
    ]
    (line,) = logs
    assert (line["proposal_id"], line["applied_version"]) == (applied.id, 2)
    assert (line["applied_changes"], line["pending_changes"]) == (2, 0)
    assert line["rules"] == ["overperformance"]
    before = await _state(sessionmaker, alice)
    assert await review_program(ctx, alice.id, SUNDAY) == "already_reviewed"
    assert await _state(sessionmaker, alice) == before


@pytest.mark.parametrize(
    ("default", "applies"),
    [
        pytest.param(False, ["on"], id="off by default"),
        pytest.param(True, ["on", "default"], id="on by default"),
    ],
)
async def test_auto_apply_is_each_user_s_own(
    sessionmaker: Sessions, integration_settings: Settings, default: bool, applies: list[str]
) -> None:
    """Three users with the same sessions: on, off, and no choice, which is `AUTO_APPLY_MINOR`."""
    chosen = {"on": True, "off": False, "default": None}
    users = {
        name: await _strong(sessionmaker, f"{name}@example.com", choice)
        for name, choice in chosen.items()
    }
    ctx = _ctx(sessionmaker, integration_settings, auto_apply=default)
    outcomes = {name: await review_program(ctx, who.id, SUNDAY) for name, who in users.items()}
    assert [name for name, outcome in outcomes.items() if outcome == "applied"] == applies
    versions = {name: (await content_of(sessionmaker, who))[0] for name, who in users.items()}
    assert [name for name, version in versions.items() if version == 2] == applies


# ---------------------------------------------------------------- the routine push, the worker


class PushQueue(NoQueue):
    """Records each push with the version that another transaction sees at that moment."""

    def __init__(self, sessionmaker: Sessions, who: Lifter) -> None:
        self._sessionmaker, self._who = sessionmaker, who
        self.pushes: list[tuple[int, int]] = []

    async def enqueue_hevy_push_routines(self, user_id: int) -> bool:
        version, _ = await content_of(self._sessionmaker, self._who)
        self.pushes.append((user_id, version))
        return True


@pytest.mark.parametrize(
    ("auto_apply", "hevy", "pushed"),
    [
        pytest.param(True, True, True, id="a version written"),
        pytest.param(False, True, False, id="only a proposal"),
        pytest.param(True, False, False, id="Hevy off"),
    ],
)
async def test_a_version_the_review_wrote_queues_the_routine_push(
    sessionmaker: Sessions,
    integration_settings: Settings,
    bob: Lifter,
    auto_apply: bool,
    hevy: bool,
    pushed: bool,
) -> None:
    """After the commit (P9.17): the job that reads it sees version 2."""
    alice = await _strong(sessionmaker, "alice@example.com", None)
    queue = PushQueue(sessionmaker, alice)
    settings = integration_settings.model_copy(update={"hevy_enabled": hevy})
    await review_program(
        _ctx(sessionmaker, settings, queue, auto_apply=auto_apply), alice.id, SUNDAY
    )
    assert queue.pushes == ([(alice.id, 2)] if pushed else [])


async def test_the_burst_worker_runs_the_review(
    sessionmaker: Sessions, integration_settings: Settings, alice: Lifter, bob: Lifter
) -> None:
    """Linux only: arq's `Worker.close` sends SIGUSR1. As production builds it: the registered
    functions and `startup`, the job queued by name with its Sunday. A try that fails is not tried
    again, so none may. No result is kept: the next hour's run can queue the review again."""
    await _stall(sessionmaker, alice)
    worker = Worker(
        functions=WorkerSettings.functions,
        on_startup=WorkerSettings.on_startup,
        on_shutdown=WorkerSettings.on_shutdown,
        redis_settings=redis_settings(integration_settings),
        ctx={"settings": integration_settings, "clock": lambda: NOW},
        burst=True,
        poll_delay=0.01,
        handle_signals=False,
    )
    pool = create_arq_redis(integration_settings)
    try:
        queue = ArqJobQueue(pool)
        assert await queue.enqueue_program_review(alice.id, SUNDAY)
        assert not await queue.enqueue_program_review(alice.id, SUNDAY)
        try:
            await worker.async_run()
        finally:
            await worker.close()
        assert (worker.jobs_complete, worker.jobs_failed) == (1, 0)
        assert await queue.enqueue_program_review(alice.id, SUNDAY)
    finally:
        await pool.aclose()
    (made,) = await _proposals(sessionmaker, alice)
    assert (made.status, made.review_date) == ("pending", SUNDAY)
    assert await _proposals(sessionmaker, bob) == []
