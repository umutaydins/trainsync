"""`/v1/proposals`: the caller's proposals, and approving or rejecting one (P9.5, ADR 0045).

Another user's proposal answers as one that does not exist (ADR 0035).
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Path, Query
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.core.deps import ClockDep, JobQueueDep, SessionmakerDep, SettingsDep
from trainsync.core.errors import UNAUTHORIZED, error
from trainsync.core.logging import get_logger
from trainsync.modules.auth.dependencies import CurrentUser
from trainsync.modules.auth.service import Principal
from trainsync.modules.nutrition.repository import NutritionRepository
from trainsync.modules.proposals.approval import (
    DECIDED,
    INCOMPLETE_GROUP,
    PROPOSAL_NOT_FOUND,
    STALE,
    approve,
    not_found,
    reject,
)
from trainsync.modules.proposals.models import Proposal, ProposalStatus
from trainsync.modules.proposals.nutrition.approval import is_stale
from trainsync.modules.proposals.nutrition.inputs import active_weight_goal
from trainsync.modules.proposals.repository import ProposalRepository
from trainsync.modules.proposals.schemas import (
    REJECT_EXAMPLE,
    ApproveIn,
    ProposalOut,
    ProposalPage,
    RejectIn,
    exercises_named,
)
from trainsync.modules.stats.periods import local_today
from trainsync.modules.training.repository import ExerciseRepository, ProgramRepository
from trainsync.modules.training.routes.workout_common import queue_routine_push
from trainsync.modules.training.schemas import ExerciseOut

log = get_logger(__name__)

router = APIRouter(prefix="/v1/proposals", tags=["proposals"], responses=UNAUTHORIZED)

PAGE_DEFAULT = 20
PAGE_MAX = 100

NOT_FOUND = error("No such proposal of yours", PROPOSAL_NOT_FOUND)

ProposalId = Annotated[int, Path(examples=[12])]


async def answers(
    session: AsyncSession, principal: Principal, rows: Sequence[Proposal], now: datetime
) -> list[ProposalOut]:
    """The user's proposals as every route here answers them, the drafts' included."""
    user_id = principal.user_id
    ids = sorted({i for row in rows for i in exercises_named(row)})
    known = await ExerciseRepository(session, user_id).by_ids(ids)
    exercises = {i: ExerciseOut.from_row(row) for i, row in known.items()}
    programs = await ProgramRepository(session, user_id).all()
    versions = {program.id: program.current_version for program in programs}
    profile = await NutritionRepository(session, user_id).profile()
    goal = await active_weight_goal(session, user_id)
    today = local_today(now, ZoneInfo(principal.timezone))

    def stale(row: Proposal) -> bool:
        if row.program_id is None:
            return is_stale(row, profile, goal, today)
        return versions.get(row.program_id) != row.base_version

    return [
        ProposalOut.from_row(
            row, exercises, stale=row.status == ProposalStatus.PENDING and stale(row)
        )
        for row in rows
    ]


def _log_decided(user_id: int, answer: ProposalOut) -> None:
    """After the commit. Ids and counts: never the note, a weight or the changes."""
    log.info(
        "proposal_decided",
        user_id=user_id,
        proposal_id=answer.id,
        outcome=answer.status.value,
        changes=sum(change.applied for change in answer.changes),
        version=answer.applied_version,
    )


@router.get(
    "",
    summary="List proposals",
    description=(
        "Your proposals, newest first, keyset-paginated by id: pass `next_before` back as "
        "`before`. A proposal holds typed changes and the reasons for them: to a program "
        "(ADR 0043), or for `kind` `nutrition` to the calorie and protein targets of "
        "`/v1/nutrition/profile` (ADR 0046). Nothing changes until you approve it, except minor "
        "changes to a program while `auto_apply_minor` of `/v1/me/settings` is on (ADR 0045)."
    ),
    response_model=ProposalPage,
)
async def list_proposals(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    settings: SettingsDep,
    clock: ClockDep,
    status_is: Annotated[
        ProposalStatus | None,
        Query(alias="status", description="Only these; omitted: all", examples=["pending"]),
    ] = None,
    program_id: Annotated[
        int | None, Query(ge=1, description="Only this program's; omitted: all", examples=[3])
    ] = None,
    limit: Annotated[int, Query(ge=1, le=PAGE_MAX)] = PAGE_DEFAULT,
    before: Annotated[
        int | None,
        Query(
            ge=1,
            description="Proposals with a lower id: `next_before` of the page before",
            examples=[11],
        ),
    ] = None,
) -> ProposalPage:
    async with sessionmaker() as session:
        rows, next_before = await ProposalRepository(session, principal.user_id).page(
            limit, before, status=status_is, program_id=program_id
        )
        items = await answers(session, principal, rows, clock())
    return ProposalPage(
        items=items, next_before=next_before, llm_enabled=settings.proposals_llm_active
    )


@router.get(
    "/{proposal_id}",
    summary="Get a proposal",
    response_model=ProposalOut,
    responses={404: NOT_FOUND},
)
async def get_proposal(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    clock: ClockDep,
    proposal_id: ProposalId,
) -> ProposalOut:
    async with sessionmaker() as session:
        row = await ProposalRepository(session, principal.user_id).get(proposal_id)
        if row is None:
            raise not_found()
        (answer,) = await answers(session, principal, [row], clock())
    return answer


@router.post(
    "/{proposal_id}/approve",
    summary="Approve a proposal",
    description=(
        "Applies every change, or the ones `changes` names, as one new version of the program "
        "with `change_source` `engine`, or `llm` for a proposal with `source` `llm`, and the "
        "`rule` of each reason that went in as its reason. The changes of a "
        "reason with `atomic` are applied together or not at all. For `kind` `nutrition` it "
        "writes the targets into the nutrition profile instead and changes nothing else there; "
        "`before` of each change keeps the target it replaced. A proposal is decided once, and "
        "can no longer be approved once it is `stale`."
    ),
    response_model=ProposalOut,
    responses={
        400: error(
            "An exercise the changes plan does not exist any more", "unknown exercise ids: [999]"
        ),
        404: NOT_FOUND,
        409: error(
            "It was decided before (`proposal_decided`), or what it was computed from has changed "
            "since it was made, or it is too old, as `stale` says (`proposal_stale`)",
            STALE,
        ),
        422: error(
            "`changes` names one it does not hold (`unknown_change`), a part of the changes that "
            "go together (`incomplete_group`) or a selection the program cannot take "
            "(`selection_not_applicable`); or the body is not valid, with the list of errors",
            INCOMPLETE_GROUP,
        ),
    },
)
async def approve_proposal(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    settings: SettingsDep,
    clock: ClockDep,
    queue: JobQueueDep,
    proposal_id: ProposalId,
    body: ApproveIn,
) -> ProposalOut:
    now = clock()
    async with sessionmaker.begin() as session:
        approved = await approve(session, principal.user_id, proposal_id, body.changes, now)
        (answer,) = await answers(session, principal, [approved.proposal], now)
    _log_decided(principal.user_id, answer)
    # After the commit: a new version of the active program changes its routines (P9.17).
    if approved.active:
        await queue_routine_push(queue, settings, principal.user_id)
    return answer


@router.post(
    "/{proposal_id}/reject",
    summary="Reject a proposal",
    description="Changes nothing in the program. The body, and the note in it, are optional.",
    response_model=ProposalOut,
    responses={
        404: NOT_FOUND,
        409: error("It was decided before (`proposal_decided`)", DECIDED),
    },
)
async def reject_proposal(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    clock: ClockDep,
    proposal_id: ProposalId,
    # An optional body is documented as "this or null", which hides the model's own example.
    body: Annotated[
        RejectIn | None, Body(openapi_examples={"note": {"value": REJECT_EXAMPLE}})
    ] = None,
) -> ProposalOut:
    note = None if body is None else body.note
    now = clock()
    async with sessionmaker.begin() as session:
        row = await reject(session, principal.user_id, proposal_id, note, now)
        (answer,) = await answers(session, principal, [row], now)
    _log_decided(principal.user_id, answer)
    return answer
