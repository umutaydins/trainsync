"""Why a proposal changes what it does, as a short text in the user's language (P9.7, ADR 0047).

Of a program's proposal the model writes it, in the order of `draft.py`: a session that reads and is
closed; the count of the day, one with the drafts; the call, with nothing held; then the checks. A
text that breaks one is not shown, and there is no second call. Of a nutrition proposal it is a
fixed text (`nutrition/explanation.py`), without a call and without a count.

Neither is stored or logged: each request makes it anew.
"""

from time import perf_counter

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.logging import get_logger
from trainsync.core.settings import BotLang, Settings
from trainsync.integrations.anthropic.quota import Asker, DailyQuota
from trainsync.integrations.anthropic.structured import LanguageModel
from trainsync.modules.auth.service import Principal
from trainsync.modules.coach.guardrails import violations
from trainsync.modules.proposals.approval import not_found
from trainsync.modules.proposals.changes import stored_changes, stored_reasons
from trainsync.modules.proposals.llm.draft import MS_PER_SECOND
from trainsync.modules.proposals.llm.explanation_facts import explanation_facts
from trainsync.modules.proposals.llm.numbers import grounded
from trainsync.modules.proposals.llm.prompt import EXPLANATION_PROMPT
from trainsync.modules.proposals.llm.refusals import DAILY_LIMIT, LLM_NO_ANSWER, no_answer
from trainsync.modules.proposals.llm.schemas import ExplanationOut
from trainsync.modules.proposals.models import ProposalKind
from trainsync.modules.proposals.nutrition.changes import stored_target_reasons, stored_targets
from trainsync.modules.proposals.nutrition.explanation import targets_text
from trainsync.modules.proposals.repository import ProposalRepository
from trainsync.modules.proposals.schemas import exercises_named
from trainsync.modules.training.repository import ExerciseRepository
from trainsync.modules.users.settings import effective_for

log = get_logger(__name__)

MAX_TEXT_LENGTH = 1200

EXPLAINED = "explained"
TOO_LONG = "too_long"
UNGROUNDED = "ungrounded"


async def explain(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    model: LanguageModel,
    quota: DailyQuota,
    principal: Principal,
    proposal_id: int,
) -> ExplanationOut:
    """The text for a proposal of the user's, whatever became of it. Raises the route's refusal."""
    user_id = principal.user_id
    async with sessionmaker() as session:
        row = await ProposalRepository(session, user_id).get(proposal_id)
        if row is None:
            raise not_found()
        lang = (await effective_for(session, settings, user_id, principal.timezone)).lang
        named = await ExerciseRepository(session, user_id).by_ids(exercises_named(row))
    if row.kind == ProposalKind.NUTRITION:
        targets, why = stored_targets(row.payload), stored_target_reasons(row.reasons)
        return ExplanationOut(text=targets_text(targets, why, lang), lang=lang, source="rules")

    if not await quota.allow(Asker(user_id, principal.timezone, unlimited=principal.is_owner)):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, DAILY_LIMIT)
    # The names the user gave are not among them: such an exercise is a "custom exercise".
    names = {exercise.id: exercise.name for exercise in named.values() if not exercise.is_custom}
    content = explanation_facts(
        stored_changes(row.payload), stored_reasons(row.reasons), names, lang
    )
    started = perf_counter()
    answer = await model.ask(system=EXPLANATION_PROMPT, content=content, read=str)
    duration_ms = round((perf_counter() - started) * MS_PER_SECOND, 1)
    text = answer.value
    flaw = None if text is None else flaw_of(text, lang, content)
    # What became of it and what it cost: never the text, nor a number in it.
    log.info(
        "proposal_explained",
        user_id=user_id,
        proposal_id=proposal_id,
        outcome=answer.outcome.value if text is None else flaw or EXPLAINED,
        lang=lang,
        model=answer.model,
        llm_in=answer.tokens_in,
        llm_out=answer.tokens_out,
        duration_ms=duration_ms,
    )
    if text is None:
        raise no_answer(answer.outcome)
    if flaw is not None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, LLM_NO_ANSWER)
    return ExplanationOut(text=text, lang=lang, source="llm")


def flaw_of(text: str, lang: BotLang, content: str) -> str | None:
    """Why the text is not shown: too long, a number that was not sent, or the first guard rail it
    breaks (ADR 0030)."""
    if len(text) > MAX_TEXT_LENGTH:
        return TOO_LONG
    if not grounded(text, lang, content):
        return UNGROUNDED
    broken = violations(text, line=False)
    return broken[0].value if broken else None
