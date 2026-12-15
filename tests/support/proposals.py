"""Proposals for tests, inserted as the weekly review inserts them: through the repository."""

from collections.abc import Sequence
from datetime import date
from typing import Any

from pydantic import TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.modules.proposals.changes import ProposedChange, Reason
from trainsync.modules.proposals.repository import ProposalRepository

SUNDAY = date(2026, 12, 13)
REASONS: TypeAdapter[list[Reason]] = TypeAdapter(list[Reason])


async def add_proposal(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    program_id: int,
    changes: Sequence[dict[str, Any]],
    reasons: Sequence[dict[str, Any]],
    *,
    base_version: int = 1,
    review_date: date = SUNDAY,
) -> int:
    """A pending proposal with these lists, written by hand in the stored form; returns its id."""
    async with sessionmaker.begin() as session:
        row = await ProposalRepository(session, user_id).add(
            program_id=program_id,
            base_version=base_version,
            review_date=review_date,
            changes=[ProposedChange.model_validate(change) for change in changes],
            reasons=REASONS.validate_python(list(reasons)),
        )
        return row.id


def sets_change(exercise_id: int, before: int, after: int, *, day: int = 0) -> dict[str, Any]:
    """A change of the sets of a day's first exercise, for the first reason of a list."""
    return {
        "change": {
            "type": "sets_changed",
            "day_index": day,
            "position": 0,
            "exercise_id": exercise_id,
            "before": before,
            "after": after,
        },
        "reason": 0,
        "minor": False,
    }


def volume_reason() -> dict[str, Any]:
    return {
        "rule": "volume_rebalance",
        "atomic": False,
        "muscle": "chest",
        "weekly_sets": 5,
        "bound": 6,
    }
