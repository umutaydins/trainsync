"""Users whom a proposal of the weekly review fits, and one proposal of each kind for them, for what
sends a proposal or answers its buttons through the database (P9.9). Invented values only."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account
from tests.support.eaters import add_eater
from tests.support.lifters import BENCH, SQUAT, add_program
from tests.support.linked import link_chat
from tests.support.proposals import (
    add_nutrition_proposal,
    add_proposal,
    draft_reason,
    protein_target,
    sets_change,
    volume_reason,
)
from tests.support.reviews import ex, program
from trainsync.modules.nutrition.models import NutritionProfile
from trainsync.modules.proposals.models import ProposalSource
from trainsync.modules.stats.models import Goal, GoalKind
from trainsync.modules.training.program_snapshot import ProgramSnapshot

type Sessions = async_sessionmaker[AsyncSession]

D = Decimal


@dataclass
class User:
    account: Account
    zone: ZoneInfo
    chat: int
    program: int
    content: ProgramSnapshot
    exercise: int
    protein: int  # the target before a proposal

    @property
    def id(self) -> int:
        return self.account.id


async def add_user(
    sessionmaker: Sessions,
    email: str,
    zone: ZoneInfo,
    chat: int,
    protein: int,
    *,
    exercise: int = BENCH,
    sets: int = 5,
    **settings: Any,
) -> User:
    """180 cm, with a goal for the scale and an active program of one exercise."""
    content = program([ex(exercise, sets, 5, 8, 60)])
    account = await add_eater(
        sessionmaker,
        email,
        zone,
        NutritionProfile(
            sex="male",
            birth_year=1991,
            height_cm=D("180.0"),
            activity_baseline="light",
            protein_target_g=protein,
        ),
        {},
        {},
        Goal(kind=GoalKind.WEIGHT.value, target=D("75.00"), active=True),
    )
    async with sessionmaker.begin() as session:
        await add_program(session, account.id, program([ex(SQUAT, 1, 1, 1)]), active=False)
        program_id, _ = await add_program(session, account.id, content)
    await link_chat(sessionmaker, chat, account.id, **settings)
    return User(account, zone, chat, program_id, content, exercise, protein)


async def propose(
    sessionmaker: Sessions,
    user: User,
    *,
    source: ProposalSource = ProposalSource.RULES,
    **fields: Any,
) -> int:
    """One set more of the first exercise."""
    planned = user.content.days[0].exercises[0]
    reason = volume_reason() if source is ProposalSource.RULES else draft_reason(user.exercise)
    return await add_proposal(
        sessionmaker,
        user.id,
        user.program,
        [sets_change(user.exercise, planned.sets, planned.sets + 1)],
        [reason],
        source=source,
        **fields,
    )


async def propose_targets(sessionmaker: Sessions, user: User) -> int:
    """130 g of protein."""
    return await add_nutrition_proposal(sessionmaker, user.id, [protein_target(user.protein)])
