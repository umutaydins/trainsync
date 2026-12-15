"""A user's proposals (P9.5, ADR 0045; ADR 0035: every read and write is the user's)."""

from collections.abc import Sequence
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.proposals.changes import ProposedChange, Reason
from trainsync.modules.proposals.models import (
    Proposal,
    ProposalKind,
    ProposalSource,
    ProposalStatus,
)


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
        reads its status under this lock. A transaction that also writes the program has locked
        the program's row before (ADR 0045, "Locks")."""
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
        """The program's proposals of the reviews from one Sunday to another, both included,
        whatever became of them, oldest first."""
        stmt = (
            select(Proposal)
            .where(
                Proposal.user_id == self._user_id,
                Proposal.program_id == program_id,
                Proposal.review_date.between(first, last),
            )
            .order_by(Proposal.id)
        )
        return list(await self._session.scalars(stmt))

    async def add(
        self,
        *,
        program_id: int,
        base_version: int,
        review_date: date,
        changes: Sequence[ProposedChange],
        reasons: Sequence[Reason],
    ) -> Proposal:
        """A pending proposal of the weekly review for the user's program."""
        row = Proposal(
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
        self._session.add(row)
        await self._session.flush()
        return row
