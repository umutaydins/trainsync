"""One weekly review of one user's calorie and protein targets (P9.6, ADR 0046).

A review is of a local Sunday of the user's, on the evening of the review of their program
(`proposals/review.py`), but a job of its own: an error in one does not cost the user the other.

It is one transaction. Locks, in the order an approval takes them (`proposals/approval.py`): the
user's row shared, so that the purge of the account waits; the nutrition profile, so that no target
moves between the read and the write and two runs take turns; then proposals. Nothing here writes a
target or reads `auto_apply_minor`: a target is the user's to approve.
"""

from dataclasses import dataclass, replace
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.modules.auth.repository import UserRepository
from trainsync.modules.nutrition.repository import NutritionRepository
from trainsync.modules.proposals.models import ProposalKind
from trainsync.modules.proposals.nutrition.inputs import Missing, read_targets
from trainsync.modules.proposals.nutrition.targets import propose
from trainsync.modules.proposals.repository import ProposalRepository
from trainsync.modules.proposals.review import ALREADY_REVIEWED, NO_USER, NOTHING, PROPOSED


@dataclass(frozen=True, slots=True)
class TargetsReviewed:
    """What one run did, as ids and counts (the fields of its log line)."""

    outcome: str  # a constant of `proposals/review.py`, or what the user lacks (`Missing`)
    proposal_id: int | None = None
    changes: int = 0
    expired: int = 0  # nutrition proposals of earlier Sundays


async def run_target_review(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, review_date: date, now: datetime
) -> TargetsReviewed:
    """Review the user's targets as of this Sunday: what waits from an earlier one expires, and the
    targets that the rule finds become a proposal that waits for the user."""
    async with sessionmaker.begin() as session:
        user = await UserRepository(session).hold_shared(user_id)
        if user is None:  # the account was deleted after the cron queued the job
            return TargetsReviewed(NO_USER)
        await NutritionRepository(session, user_id).locked_profile()
        proposals = ProposalRepository(session, user_id)
        expired = await proposals.expire(ProposalKind.NUTRITION, review_date, now)
        done = await _review(session, user_id, review_date, ZoneInfo(user.timezone))
        return replace(done, expired=expired)


async def _review(
    session: AsyncSession, user_id: int, review_date: date, zone: ZoneInfo
) -> TargetsReviewed:
    proposals = ProposalRepository(session, user_id)
    if await proposals.nutrition_since(review_date):  # whatever became of it
        return TargetsReviewed(ALREADY_REVIEWED)
    review = await read_targets(session, user_id, review_date, zone)
    if isinstance(review, Missing):
        return TargetsReviewed(review.value)
    targets = propose(review)
    if not targets:  # why is told nowhere: it can be an age or a weight
        return TargetsReviewed(NOTHING)
    made = await proposals.add_nutrition(review_date, targets)
    return TargetsReviewed(PROPOSED, made.id, len(targets))
