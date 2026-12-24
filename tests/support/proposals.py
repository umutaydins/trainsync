"""Proposals for tests, inserted as the weekly review inserts them: through the repository."""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.modules.proposals.changes import ProposedChange, Reason
from trainsync.modules.proposals.models import ProposalSource
from trainsync.modules.proposals.nutrition.changes import (
    ProteinTargetChanged,
    ProteinTargetReason,
)
from trainsync.modules.proposals.nutrition.targets import Target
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
    source: ProposalSource = ProposalSource.RULES,
) -> int:
    """A pending proposal with these lists, written by hand in the stored form; returns its id."""
    async with sessionmaker.begin() as session:
        row = await ProposalRepository(session, user_id).add(
            program_id=program_id,
            base_version=base_version,
            review_date=review_date,
            changes=[ProposedChange.model_validate(change) for change in changes],
            reasons=REASONS.validate_python(list(reasons)),
            source=source,
        )
        return row.id


async def add_nutrition_proposal(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    targets: Sequence[Target],
    *,
    review_date: date = SUNDAY,
) -> int:
    """A pending proposal of these targets (`nutrition/targets.py`); returns its id. An approval
    refuses it from eight days after `review_date` on, by the app's clock on the user's local day:
    an app that keeps the machine's clock needs a date taken from it."""
    async with sessionmaker.begin() as session:
        return (await ProposalRepository(session, user_id).add_nutrition(review_date, targets)).id


def protein_target(before: int | None) -> Target:
    """130 g of protein for someone of 180 cm and 80 kg: 1.6 x 80 = 128."""
    return Target(
        ProteinTargetChanged(type="protein_target_changed", before=before, after=130),
        ProteinTargetReason(
            rule="protein_target",
            atomic=False,
            trend_kg=Decimal(80),
            weight_kg=Decimal(80),
            low_g=Decimal(128),
            high_g=Decimal(176),
        ),
    )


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


def draft_reason(exercise_id: int) -> dict[str, Any]:
    """Of a place that a draft changes (P9.7)."""
    return {
        "rule": "llm_draft",
        "atomic": True,
        "exercise_id": exercise_id,
        "muscle": "chest",
        "weekly_sets_before": 12,
        "weekly_sets_after": 13,
    }
