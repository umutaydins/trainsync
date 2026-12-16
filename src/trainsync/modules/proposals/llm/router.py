"""`/v1/proposals/draft` and `/v1/proposals/{proposal_id}/explanation` (P9.7, ADR 0047).

The routes are registered whether the feature is on or off, so the API document always lists them;
while it is off each answers `404 llm_disabled`, before the fields of the body are judged.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status

from trainsync.core.deps import ClockDep, RedisDep, SessionmakerDep, SettingsDep
from trainsync.core.errors import UNAUTHORIZED, error
from trainsync.integrations.anthropic.quota import DailyQuota
from trainsync.integrations.anthropic.structured import LanguageModel
from trainsync.modules.auth.dependencies import CurrentUser
from trainsync.modules.auth.service import Principal
from trainsync.modules.proposals.llm.draft import draft
from trainsync.modules.proposals.llm.explain import explain
from trainsync.modules.proposals.llm.refusals import (
    DAILY_LIMIT,
    LLM_DISABLED,
    LLM_NO_ANSWER,
    LLM_UNAVAILABLE,
    MENTIONS_PAIN,
    PROPOSAL_PENDING,
)
from trainsync.modules.proposals.llm.schemas import DraftIn, DraftOut, ExplanationOut
from trainsync.modules.proposals.router import ProposalId, answers

# Drafts and explanations count together, and apart from the bot's questions.
DAILY_KEY = "proposals_llm:daily"

LIMITED = error(
    "Your drafts and explanations of today, in your time zone, are used up (`llm_daily_limit`)",
    DAILY_LIMIT,
)


def require_llm(principal: CurrentUser, settings: SettingsDep) -> Principal:
    """The signed-in user, while the feature is on: 401 comes before 404."""
    if not settings.proposals_llm_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, LLM_DISABLED)
    return principal


def get_model(request: Request) -> LanguageModel:
    """The process's own; there is one while the feature is on (`require_llm`)."""
    model: LanguageModel = request.app.state.llm
    return model


def get_quota(redis: RedisDep, settings: SettingsDep, clock: ClockDep) -> DailyQuota:
    return DailyQuota(redis, settings.proposals_llm_daily_limit, clock, DAILY_KEY)


LlmUser = Annotated[Principal, Depends(require_llm)]
ModelDep = Annotated[LanguageModel, Depends(get_model)]
QuotaDep = Annotated[DailyQuota, Depends(get_quota)]

router = APIRouter(prefix="/v1/proposals", tags=["proposals"], responses=UNAUTHORIZED)


@router.post(
    "/draft",
    summary="Ask for changes to the active program",
    description=(
        "Sends what you wrote in `request` to Anthropic, an AI provider, with the plan of your "
        "active program: its goal and weekdays, and each exercise with its muscle, equipment, "
        "sets, reps and rest. Your body weight, your food, the weights you lifted, your name and "
        "the names you gave are not sent. The model answers with changes to sets, rep ranges, "
        "rests or exercises. The rules judge each one: what stands becomes one pending proposal "
        "with `source` `llm`, what does not is named in `left_out`. Nothing changes until you "
        "approve it (ADR 0047). It can take up to 25 seconds."
    ),
    response_model=DraftOut,
    responses={
        404: error(
            "Drafts are off on this server (`llm_disabled`, whatever the fields of the body hold), "
            "or you have no active program (`no active program`)",
            LLM_DISABLED,
        ),
        409: error(
            "A proposal for the program waits for you (`proposal_pending`): approve or reject it "
            "first; or the program changed while the model answered (`program_changed`)",
            PROPOSAL_PENDING,
        ),
        422: error(
            "`request` speaks of pain or illness (`mentions_pain`) or of distress "
            "(`mentions_distress`), and was not sent; or the body is not valid, with the list of "
            "errors",
            MENTIONS_PAIN,
        ),
        429: LIMITED,
        503: error(
            "The AI provider did not answer (`llm_unavailable`), not within 25 seconds "
            "(`llm_timeout`), or with nothing that can be used (`llm_no_answer`). Nothing was "
            "stored",
            LLM_UNAVAILABLE,
        ),
    },
)
async def draft_changes(
    principal: LlmUser,
    body: DraftIn,
    sessionmaker: SessionmakerDep,
    settings: SettingsDep,
    clock: ClockDep,
    model: ModelDep,
    quota: QuotaDep,
) -> DraftOut:
    made = await draft(sessionmaker, settings, model, quota, principal, body.request, clock())
    if made.proposal is None:
        return DraftOut(left_out=made.left_out)
    async with sessionmaker() as session:
        (answer,) = await answers(session, principal, [made.proposal], clock())
    return DraftOut(proposal=answer, left_out=made.left_out)


@router.post(
    "/{proposal_id}/explanation",
    summary="Explain a proposal",
    description=(
        "A short text in your language on why the proposal changes what it does, for a proposal "
        "of any `status`. For `kind` `program` it sends the exercises and the numbers of the "
        "changes and their reasons to Anthropic, an AI provider, the weights you lifted among "
        "them; the names you gave and your body weight are not sent. Every number of the text is "
        "one of those sent, or the text is not shown. For `kind` `nutrition` it is a fixed text "
        "from the reasons, and nothing is sent. The text is not stored: each call makes it anew "
        "(ADR 0047)."
    ),
    response_model=ExplanationOut,
    responses={
        404: error(
            "Explanations are off on this server (`llm_disabled`), or no such proposal of yours "
            "(`proposal not found`)",
            LLM_DISABLED,
        ),
        429: LIMITED,
        503: error(
            "The AI provider did not answer (`llm_unavailable`), not within 25 seconds "
            "(`llm_timeout`), or with a text that cannot be shown (`llm_no_answer`); never for "
            "`kind` `nutrition`",
            LLM_NO_ANSWER,
        ),
    },
)
async def explain_proposal(
    principal: LlmUser,
    proposal_id: ProposalId,
    sessionmaker: SessionmakerDep,
    settings: SettingsDep,
    model: ModelDep,
    quota: QuotaDep,
) -> ExplanationOut:
    return await explain(sessionmaker, settings, model, quota, principal, proposal_id)
