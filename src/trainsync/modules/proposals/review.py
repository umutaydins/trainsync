"""One weekly review of one user's active program (P9.5, ADR 0045), and who is due for that one or
for the one of their calorie and protein targets (`nutrition/review.py`, ADR 0046).

A review is of a local Sunday of the user's, from 20:00 on:

1. What still waits for a program from an earlier Sunday expires, whatever the program.
2. The read (`inputs.py`) and the rules, without a lock. A program that has a proposal of this
   Sunday was reviewed, whatever became of that proposal.
3. One transaction writes what the rules found. Locks: the program row, then proposal rows, then
   the program's content, as an approval takes them (`approval.py`). A program that is not as it
   was read makes the run start over: nothing is written over a version it has not seen. A draft
   that waits for the program expires there (`llm/draft.py`, ADR 0047): the rules go first. It is
   read nowhere, so a run writes the same with and without one.

With `auto_apply_minor` on, a firing whose changes are all minor goes into the program at once, as
an `applied` proposal. What is left for the user to decide is built on the program after it, so it
is not stale from the start.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.logging import get_logger
from trainsync.core.settings import Settings
from trainsync.modules.auth.models import User
from trainsync.modules.auth.repository import UserRepository
from trainsync.modules.nutrition.models import NutritionProfile
from trainsync.modules.proposals.apply import apply
from trainsync.modules.proposals.build import build
from trainsync.modules.proposals.changes import version_reason
from trainsync.modules.proposals.inputs import read_review
from trainsync.modules.proposals.models import Proposal, ProposalKind, ProposalStatus
from trainsync.modules.proposals.repository import ProposalRepository
from trainsync.modules.proposals.rules import evaluate
from trainsync.modules.proposals.rules.values import Firing, Review
from trainsync.modules.stats.models import Goal, GoalKind
from trainsync.modules.training.models import ChangeSource, Program
from trainsync.modules.training.program_snapshot import ProgramSnapshot
from trainsync.modules.training.repository import ProgramRepository
from trainsync.modules.training.workout_detail import progression_rules
from trainsync.modules.users.settings import effective_for

log = get_logger(__name__)

SUNDAY = 6
REVIEW_TIME = time(20)

NO_USER = "no_user"
NO_PROGRAM = "no_program"
ALREADY_REVIEWED = "already_reviewed"
NOTHING = "nothing"
PROPOSED = "proposed"
APPLIED = "applied"

Sessionmaker = async_sessionmaker[AsyncSession]


class ProgramMovedError(Exception):
    """The program is not as the review read it: changed, deleted, or not the active one."""


@dataclass(frozen=True, slots=True)
class Reviewed:
    """What one run did, as ids and counts (the fields of its log line)."""

    outcome: str
    program_id: int | None = None
    proposal_id: int | None = None  # what waits for the user; else what was applied
    rules: tuple[str, ...] = ()  # that fired, each once
    pending_changes: int = 0
    applied_changes: int = 0
    applied_version: int | None = None
    expired: int = 0  # program proposals of earlier days, and a draft that gave way


def due(now: datetime, zone: ZoneInfo) -> date | None:
    """The local Sunday to review, from 20:00 to its end; None at any other time."""
    local = now.astimezone(zone)
    return local.date() if local.weekday() == SUNDAY and local.time() >= REVIEW_TIME else None


@dataclass(frozen=True, slots=True)
class ReviewsDue:
    """Which reviews of this Sunday a user is due for; at least one."""

    user_id: int
    sunday: date
    program: bool
    targets: bool


def _waits(kind: ProposalKind) -> ColumnElement[bool]:
    """The user has a proposal of this kind that waits: it has to expire, whatever else they have
    by now."""
    pending = Proposal.status == ProposalStatus.PENDING.value
    return User.id.in_(select(Proposal.user_id).where(Proposal.kind == kind.value, pending))


async def reviews_due(sessionmaker: Sessionmaker, now: datetime) -> list[ReviewsDue]:
    """The users who are due now, each with their Sunday: for a review of the program with an active
    one, for a review of the targets with a nutrition profile and an active weight goal, and for
    either with a proposal of its kind that waits."""
    weight_goal = select(Goal.user_id).where(Goal.active, Goal.kind == GoalKind.WEIGHT.value)
    program = or_(
        User.id.in_(select(Program.user_id).where(Program.active)), _waits(ProposalKind.PROGRAM)
    )
    targets = or_(
        and_(User.id.in_(select(NutritionProfile.user_id)), User.id.in_(weight_goal)),
        _waits(ProposalKind.NUTRITION),
    )
    stmt = (
        select(User.id, User.timezone, program, targets)
        .where(User.deleted_at.is_(None), or_(program, targets))
        .order_by(User.id)
    )
    async with sessionmaker() as session:
        users = (await session.execute(stmt)).all()
    found = []
    for user_id, timezone, of_program, of_targets in users:
        try:
            sunday = due(now, ZoneInfo(timezone))
        except (ZoneInfoNotFoundError, ValueError):  # every write path refuses such a zone
            log.warning("program_review_zone_unknown", user_id=user_id)
            continue
        if sunday is not None:
            found.append(ReviewsDue(user_id, sunday, of_program, of_targets))
    return found


async def run_review(
    sessionmaker: Sessionmaker, settings: Settings, user_id: int, review_date: date, now: datetime
) -> Reviewed:
    """Review the user's active program as of this Sunday. Raises `ProgramMovedError` when the
    program moved meanwhile; what expired stays expired."""
    async with sessionmaker.begin() as session:
        user = await UserRepository(session).by_id(user_id)
        if user is None:  # the account was deleted after the cron queued the job
            return Reviewed(NO_USER)
        proposals = ProposalRepository(session, user_id)
        expired = await proposals.expire(ProposalKind.PROGRAM, review_date, now)
    zone = ZoneInfo(user.timezone)
    done = await _review(sessionmaker, settings, user_id, review_date, zone, now)
    return replace(done, expired=expired + done.expired)


async def _review(
    sessionmaker: Sessionmaker,
    settings: Settings,
    user_id: int,
    review_date: date,
    zone: ZoneInfo,
    now: datetime,
) -> Reviewed:
    async with sessionmaker() as session:
        review = await read_review(session, user_id, review_date, zone, progression_rules(settings))
        if review is None:
            return Reviewed(NO_PROGRAM)
        this_week = await ProposalRepository(session, user_id).of_reviews(
            review.program_id, review_date, review_date
        )
    if this_week:
        return Reviewed(ALREADY_REVIEWED, program_id=review.program_id)
    fired = evaluate(review)
    if not fired:
        return Reviewed(NOTHING, program_id=review.program_id)
    async with sessionmaker.begin() as session:
        return await _write(session, settings, user_id, review, fired, now)


async def _write(
    session: AsyncSession,
    settings: Settings,
    user_id: int,
    review: Review,
    fired: Sequence[Firing],
    now: datetime,
) -> Reviewed:
    """What the review found, stored under the lock of the program it was read from."""
    user = await UserRepository(session).by_id(user_id)
    if user is None:
        return Reviewed(NO_USER)
    program = await ProgramRepository(session, user_id).locked(review.program_id)
    if program is None or not program.active or program.current_version != review.base_version:
        raise ProgramMovedError
    chosen = await effective_for(session, settings, user_id, user.timezone)
    minor, rest = _apart(review.content, fired) if chosen.auto_apply_minor else ([], fired)
    expired = await ProposalRepository(session, user_id).expire_draft(program.id, now)
    applied, pending = await _store(session, user_id, review, minor, rest, now)
    return replace(_reviewed(review, fired, applied, pending), expired=expired)


async def _store(
    session: AsyncSession,
    user_id: int,
    review: Review,
    minor: Sequence[Firing],
    rest: Sequence[Firing],
    now: datetime,
) -> tuple[Proposal | None, Proposal | None]:
    """The proposal of the minor firings, which are applied as one version, and the one of the
    rest, which waits for the user on that version."""
    programs, proposals = ProgramRepository(session, user_id), ProposalRepository(session, user_id)
    changes, reasons = build(review.content, minor)
    content = apply(review.content, [change.change for change in changes])
    # The number `change` gives the version below: this transaction holds the program.
    version = review.base_version + (1 if minor else 0)
    applied = pending = None
    if minor:
        applied = await proposals.add_applied(
            review.program_id,
            review.base_version,
            review.review_date,
            changes,
            reasons,
            version=version,
            now=now,
        )
    if rest:
        pending = await proposals.add(
            review.program_id, version, review.review_date, *build(content, rest)
        )
    if minor:
        written = await programs.change(
            review.program_id,
            content,
            source=ChangeSource.ENGINE,
            reason=version_reason(reasons),
        )
        if written is None or written.version != version:  # pragma: no cover - it is locked
            raise ProgramMovedError
    return applied, pending


def _apart(content: ProgramSnapshot, fired: Sequence[Firing]) -> tuple[list[Firing], list[Firing]]:
    """The firings whose changes are all minor, and the others."""
    changes, _ = build(content, fired)
    asks = {change.reason for change in changes if not change.minor}
    return (
        [firing for number, firing in enumerate(fired) if number not in asks],
        [firing for number, firing in enumerate(fired) if number in asks],
    )


def _reviewed(
    review: Review, fired: Sequence[Firing], applied: Proposal | None, pending: Proposal | None
) -> Reviewed:
    waits = pending or applied
    return Reviewed(
        outcome=APPLIED if pending is None else PROPOSED,
        program_id=review.program_id,
        proposal_id=None if waits is None else waits.id,
        rules=tuple(dict.fromkeys(firing.reason.rule for firing in fired)),
        pending_changes=0 if pending is None else len(pending.payload),
        applied_changes=0 if applied is None else len(applied.payload),
        applied_version=None if applied is None else applied.applied_version,
    )
