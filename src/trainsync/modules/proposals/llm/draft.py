"""A draft: the changes a language model gives for a user's wish, judged by the rules and stored as
one pending proposal (P9.7, ADR 0047).

In this order, so that nothing is held while the provider answers and nobody pays for a refusal:
the words of the wish; a session that reads and is closed; the count of the day; the call, without a
session, a transaction or a lock; the judgement (`bounds.py`); one transaction that writes.

Locks of the write: the user's row shared, so that the purge of the account waits; then the
program's, as every writer of its proposals takes it (ADR 0045); then proposals. What the draft was
judged against is looked at again under them, since the call takes seconds.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from time import perf_counter
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.logging import get_logger
from trainsync.core.settings import Settings
from trainsync.integrations.anthropic.draft_schema import DRAFT_SCHEMA, DraftAnswer
from trainsync.integrations.anthropic.quota import Asker, DailyQuota
from trainsync.integrations.anthropic.structured import Answer, LanguageModel
from trainsync.modules.auth.repository import UserRepository
from trainsync.modules.auth.service import Principal
from trainsync.modules.coach.guardrails import mentions_distress, mentions_pain
from trainsync.modules.proposals.build import build
from trainsync.modules.proposals.inputs import read_for_draft
from trainsync.modules.proposals.llm.bounds import judge
from trainsync.modules.proposals.llm.changes import read
from trainsync.modules.proposals.llm.facts import draft_facts
from trainsync.modules.proposals.llm.prompt import DRAFT_PROMPT
from trainsync.modules.proposals.llm.refusals import (
    DAILY_LIMIT,
    MENTIONS_DISTRESS,
    MENTIONS_PAIN,
    PROGRAM_CHANGED,
    PROPOSAL_PENDING,
    no_answer,
)
from trainsync.modules.proposals.llm.schemas import LeftOutChange
from trainsync.modules.proposals.models import Proposal, ProposalSource
from trainsync.modules.proposals.repository import ProposalRepository
from trainsync.modules.proposals.review import NOTHING, PROPOSED
from trainsync.modules.proposals.rules.values import Firing, Review
from trainsync.modules.stats.periods import local_today
from trainsync.modules.training.repository import ProgramRepository
from trainsync.modules.training.workout_detail import progression_rules

log = get_logger(__name__)

NO_PROGRAM = "no active program"
MS_PER_SECOND = 1000

Sessionmaker = async_sessionmaker[AsyncSession]


@dataclass(frozen=True, slots=True)
class Drafted:
    """What became of one call."""

    outcome: str  # `proposed`, `nothing`, what the call ended with, or the code of a 409
    proposal: Proposal | None = None
    left_out: list[LeftOutChange] = field(default_factory=list)


async def draft(
    sessionmaker: Sessionmaker,
    settings: Settings,
    model: LanguageModel,
    quota: DailyQuota,
    principal: Principal,
    wish: str,
    now: datetime,
) -> Drafted:
    """The proposal the wish leads to, if a change stood. Raises the route's refusal."""
    _require_calm(wish)
    user_id, zone = principal.user_id, ZoneInfo(principal.timezone)
    async with sessionmaker() as session:
        review = await read_for_draft(
            session, user_id, local_today(now, zone), zone, progression_rules(settings)
        )
        if review is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, NO_PROGRAM)
        if await ProposalRepository(session, user_id).waits(review.program_id):
            raise HTTPException(status.HTTP_409_CONFLICT, PROPOSAL_PENDING)
    if not await quota.allow(Asker(user_id, principal.timezone, unlimited=principal.is_owner)):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, DAILY_LIMIT)
    started = perf_counter()
    answer = await model.ask(
        system=DRAFT_PROMPT,
        content=draft_facts(review, wish),
        schema=DRAFT_SCHEMA,
        read=DraftAnswer.model_validate_json,
    )
    duration_ms = round((perf_counter() - started) * MS_PER_SECOND, 1)
    made = await _made(sessionmaker, user_id, review, answer)
    # Counts and codes: never the wish, a change or a text. `llm_in` and `llm_out` are the numbers
    # of tokens, under names that the redaction of `core/logging.py` leaves readable.
    log.info(
        "proposal_draft",
        user_id=user_id,
        program_id=review.program_id,
        proposal_id=None if made.proposal is None else made.proposal.id,
        outcome=made.outcome,
        changes=0 if made.proposal is None else len(made.proposal.payload),
        left_out_codes=dict(Counter(change.code for change in made.left_out)),
        model=answer.model,
        llm_in=answer.tokens_in,
        llm_out=answer.tokens_out,
        duration_ms=duration_ms,
    )
    if answer.value is None:
        raise no_answer(answer.outcome)
    if made.outcome in (PROPOSAL_PENDING, PROGRAM_CHANGED):
        raise HTTPException(status.HTTP_409_CONFLICT, made.outcome)
    return made


def _require_calm(wish: str) -> None:
    """Such a wish is not sent, and gets a calm answer from the client (ADR 0030, ADR 0032). Nothing
    logs it: which of the two it was is about the person."""
    if mentions_distress(wish):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, MENTIONS_DISTRESS)
    if mentions_pain(wish):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, MENTIONS_PAIN)


async def _made(
    sessionmaker: Sessionmaker, user_id: int, review: Review, answer: Answer[DraftAnswer]
) -> Drafted:
    """What the answer comes to: its changes are judged with nothing held, and only a draft that
    holds one opens a transaction."""
    if answer.value is None:
        return Drafted(answer.outcome.value)
    judged = judge(review, read(answer.value.changes))
    if not judged.firings:
        return Drafted(NOTHING, left_out=judged.left_out)
    async with sessionmaker.begin() as session:
        stored = await _store(session, user_id, review, judged.firings)
    if isinstance(stored, str):
        return Drafted(stored, left_out=judged.left_out)
    return Drafted(PROPOSED, stored, judged.left_out)


async def _store(
    session: AsyncSession, user_id: int, review: Review, firings: Sequence[Firing]
) -> Proposal | str:
    """The pending proposal; or why there is none, when the program or its proposals are not as they
    were before the call. An account that was deleted meanwhile took its program with it."""
    if await UserRepository(session).hold_shared(user_id) is None:
        return PROGRAM_CHANGED
    program = await ProgramRepository(session, user_id).locked(review.program_id)
    if program is None or not program.active or program.current_version != review.base_version:
        return PROGRAM_CHANGED
    proposals = ProposalRepository(session, user_id)
    if await proposals.waits(review.program_id):
        return PROPOSAL_PENDING
    return await proposals.add(
        review.program_id,
        review.base_version,
        review.review_date,
        *build(review.content, firings),
        source=ProposalSource.LLM,
    )
