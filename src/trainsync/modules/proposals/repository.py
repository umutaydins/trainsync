"""A user's proposals (P9.5, ADR 0045; ADR 0035: every read and write is the user's).

A draft by a language model (P9.7, ADR 0047) has the source `llm`. To the weekly review it is no
review and no part of its memory, so `of_reviews` leaves drafts out.
"""

from collections.abc import Sequence
from datetime import date, datetime

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.proposals.changes import ProposedChange, Reason
from trainsync.modules.proposals.models import (
    Proposal,
    ProposalKind,
    ProposalSource,
    ProposalStatus,
)
from trainsync.modules.proposals.nutrition.changes import ProposedTarget
from trainsync.modules.proposals.nutrition.targets import Target
from trainsync.modules.training.models import Program


class ProposalRepository:
    def __init__(self, session: AsyncSession, user_id: int) -> None:
        self._session = session
        self._user_id = user_id

    async def get(self, proposal_id: int) -> Proposal | None:
        """None for another user's proposal, as for one that does not exist."""
        found: Proposal | None = await self._session.scalar(
            select(Proposal).where(Proposal.id == proposal_id, Proposal.user_id == self._user_id)
        )
        return found

    async def locked(self, proposal_id: int) -> Proposal | None:
        """The proposal as it is now, its row locked until the transaction ends: what decides it
        reads its status under this lock. A transaction that also writes the program, or the
        nutrition profile, has locked that row before (ADR 0045 and ADR 0046, "Locks")."""
        found: Proposal | None = await self._session.scalar(
            select(Proposal)
            .where(Proposal.id == proposal_id, Proposal.user_id == self._user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return found

    async def page(
        self,
        limit: int,
        before: int | None = None,
        *,
        status: ProposalStatus | None = None,
        program_id: int | None = None,
    ) -> tuple[list[Proposal], int | None]:
        """Up to `limit` proposals with an id below `before`, newest first, and the `before` of
        the next page (`None` on the last)."""
        stmt = (
            select(Proposal)
            .where(Proposal.user_id == self._user_id)
            .order_by(Proposal.id.desc())
            .limit(limit + 1)
        )
        if before is not None:
            stmt = stmt.where(Proposal.id < before)
        if status is not None:
            stmt = stmt.where(Proposal.status == status.value)
        if program_id is not None:
            stmt = stmt.where(Proposal.program_id == program_id)
        rows = list(await self._session.scalars(stmt))
        page = rows[:limit]
        return page, page[-1].id if len(rows) > limit else None

    async def of_reviews(self, program_id: int, first: date, last: date) -> list[Proposal]:
        """The program's proposals of the weekly reviews from one day to another, both included,
        whatever became of them, oldest first. No draft is among them."""
        stmt = (
            select(Proposal)
            .where(
                Proposal.user_id == self._user_id,
                Proposal.program_id == program_id,
                Proposal.source == ProposalSource.RULES.value,
                Proposal.review_date.between(first, last),
            )
            .order_by(Proposal.id)
        )
        return list(await self._session.scalars(stmt))

    async def to_announce(self, first: date) -> list[Proposal]:
        """What the weekly reviews of this day and later ones ask the user, or applied for them,
        oldest first: for their targets, and for the program that is active now. Nothing that was
        decided or has expired, and no draft: its user asked for it a moment ago (ADR 0048)."""
        active = select(Program.id).where(Program.user_id == self._user_id, Program.active)
        open_or_applied = (ProposalStatus.PENDING.value, ProposalStatus.APPLIED.value)
        stmt = (
            select(Proposal)
            .where(
                Proposal.user_id == self._user_id,
                Proposal.source == ProposalSource.RULES.value,
                Proposal.status.in_(open_or_applied),
                Proposal.review_date >= first,
                or_(Proposal.program_id.is_(None), Proposal.program_id == active.scalar_subquery()),
            )
            .order_by(Proposal.id)
        )
        return list(await self._session.scalars(stmt))

    async def waits(self, program_id: int) -> bool:
        """Whether a proposal for the program waits for the user, of the review or a draft."""
        found = await self._session.scalar(
            select(Proposal.id).where(
                Proposal.user_id == self._user_id,
                Proposal.program_id == program_id,
                Proposal.status == ProposalStatus.PENDING.value,
            )
        )
        return found is not None

    async def nutrition_since(self, first: date) -> list[Proposal]:
        """The user's nutrition proposals of the reviews from this Sunday on, whatever became of
        them, oldest first."""
        stmt = (
            select(Proposal)
            .where(
                Proposal.user_id == self._user_id,
                Proposal.kind == ProposalKind.NUTRITION.value,
                Proposal.review_date >= first,
            )
            .order_by(Proposal.id)
        )
        return list(await self._session.scalars(stmt))

    async def expire(self, kind: ProposalKind, before: date, now: datetime) -> int:
        """Expire every proposal of this kind that still waits from a review of the user before
        this Sunday, of any program; how many. Each kind has a review of its own. It takes no
        program row (ADR 0045, "Locks")."""
        expired = await self._session.execute(
            update(Proposal)
            .where(
                Proposal.user_id == self._user_id,
                Proposal.kind == kind.value,
                Proposal.status == ProposalStatus.PENDING.value,
                Proposal.review_date < before,
            )
            .values(status=ProposalStatus.EXPIRED.value, decided_at=now)
            .returning(Proposal.id)
        )
        return len(expired.all())

    async def expire_draft(self, program_id: int, now: datetime) -> int:
        """Expire the draft that waits for the program, if one does; how many. For a transaction
        that holds the program: until it ends no new one can come."""
        expired = await self._session.execute(
            update(Proposal)
            .where(
                Proposal.user_id == self._user_id,
                Proposal.program_id == program_id,
                Proposal.source == ProposalSource.LLM.value,
                Proposal.status == ProposalStatus.PENDING.value,
            )
            .values(status=ProposalStatus.EXPIRED.value, decided_at=now)
            .returning(Proposal.id)
        )
        return len(expired.all())

    async def add(
        self,
        program_id: int,
        base_version: int,
        review_date: date,
        changes: Sequence[ProposedChange],
        reasons: Sequence[Reason],
        *,
        source: ProposalSource = ProposalSource.RULES,
    ) -> Proposal:
        """A pending proposal for the user's program, of the weekly review or a draft."""
        row = self._row(program_id, base_version, review_date, changes, reasons)
        row.source = source.value
        return await self._added(row)

    async def add_applied(
        self,
        program_id: int,
        base_version: int,
        review_date: date,
        changes: Sequence[ProposedChange],
        reasons: Sequence[Reason],
        *,
        version: int,
        now: datetime,
    ) -> Proposal:
        """Changes the review made itself, all of them in that version: nobody decides on them."""
        row = self._row(program_id, base_version, review_date, changes, reasons)
        row.status, row.decided_at = ProposalStatus.APPLIED.value, now
        row.applied_version, row.applied_changes = version, list(range(len(changes)))
        return await self._added(row)

    async def add_nutrition(self, review_date: date, targets: Sequence[Target]) -> Proposal:
        """A pending proposal of these targets, each change with a reason of its own. No change of
        a target is minor: nothing applies one without the user (ADR 0046)."""
        changes = [
            ProposedTarget(change=target.change, reason=place, minor=False)
            for place, target in enumerate(targets)
        ]
        return await self._added(
            Proposal(
                user_id=self._user_id,
                kind=ProposalKind.NUTRITION.value,
                source=ProposalSource.RULES.value,
                status=ProposalStatus.PENDING.value,
                payload=[change.model_dump(mode="json") for change in changes],
                reasons=[target.reason.model_dump(mode="json") for target in targets],
                review_date=review_date,
            )
        )

    def _row(
        self,
        program_id: int,
        base_version: int,
        review_date: date,
        changes: Sequence[ProposedChange],
        reasons: Sequence[Reason],
    ) -> Proposal:
        return Proposal(
            user_id=self._user_id,
            kind=ProposalKind.PROGRAM.value,
            program_id=program_id,
            base_version=base_version,
            source=ProposalSource.RULES.value,
            status=ProposalStatus.PENDING.value,
            payload=[change.model_dump(mode="json") for change in changes],
            reasons=[reason.model_dump(mode="json") for reason in reasons],
            review_date=review_date,
        )

    async def _added(self, row: Proposal) -> Proposal:
        self._session.add(row)
        await self._session.flush()
        return row
