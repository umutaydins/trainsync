"""Deciding a proposal: all of its changes or a selection as one version of the program, or for a
nutrition proposal as the targets of the nutrition profile; or a rejection, which changes neither
(P9.5, ADR 0045; P9.6, ADR 0046).

Locks: the row the approval changes (the program, or the profile), then the proposal's, then the
program's content, in every transaction that writes both. The checks run under them, so an approval
never writes over a version or a target it has not seen and a proposal is decided once. For targets
the user's row is held shared before them, so that the purge of an account waits.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.core.logging import get_logger
from trainsync.modules.auth.repository import UserRepository
from trainsync.modules.nutrition.repository import NutritionRepository
from trainsync.modules.proposals.apply import NotApplicableError, apply
from trainsync.modules.proposals.changes import (
    ProposedChange,
    Reason,
    stored_changes,
    stored_reasons,
    version_reason,
)
from trainsync.modules.proposals.models import Proposal, ProposalSource, ProposalStatus
from trainsync.modules.proposals.nutrition.approval import is_stale
from trainsync.modules.proposals.nutrition.changes import (
    NutritionReason,
    ProposedTarget,
    stored_target_reasons,
    stored_targets,
)
from trainsync.modules.proposals.nutrition.inputs import active_weight_goal
from trainsync.modules.proposals.repository import ProposalRepository
from trainsync.modules.stats.periods import local_today
from trainsync.modules.training.models import ChangeSource
from trainsync.modules.training.program_diff import DiffEntry, diff
from trainsync.modules.training.program_schemas import ProgramIn
from trainsync.modules.training.program_snapshot import ProgramSnapshot, snapshot_of
from trainsync.modules.training.repository import ProgramRepository
from trainsync.modules.training.routes.programs import require_exercises

log = get_logger(__name__)

PROPOSAL_NOT_FOUND = "proposal not found"
DECIDED = "proposal_decided"
STALE = "proposal_stale"
UNKNOWN_CHANGE = "unknown_change"
INCOMPLETE_GROUP = "incomplete_group"
NOT_APPLICABLE = "selection_not_applicable"


@dataclass(frozen=True, slots=True)
class Approved:
    proposal: Proposal
    active: bool  # its program is the user's active one; False for a nutrition proposal


def not_found() -> HTTPException:
    """For another user's proposal as for one that does not exist (ADR 0035)."""
    return HTTPException(status.HTTP_404_NOT_FOUND, PROPOSAL_NOT_FOUND)


async def approve(
    session: AsyncSession,
    user_id: int,
    proposal_id: int,
    selected: Sequence[int] | None,
    now: datetime,
) -> Approved:
    """Write the selected changes, or all of them for None, and record them on the proposal.
    Raises the route's refusal before anything is written."""
    found = await ProposalRepository(session, user_id).get(proposal_id)
    if found is None:
        raise not_found()
    if found.program_id is None:  # a nutrition proposal (`ck_proposals_program`)
        return await _approve_targets(session, user_id, proposal_id, selected, now)
    return await _approve_program(session, user_id, proposal_id, found.program_id, selected, now)


async def _approve_targets(
    session: AsyncSession,
    user_id: int,
    proposal_id: int,
    selected: Sequence[int] | None,
    now: datetime,
) -> Approved:
    """The targets go into the nutrition profile, which has no versions: the proposal keeps what
    was there before (ADR 0046)."""
    user = await UserRepository(session).hold_shared(user_id)
    if user is None:
        raise not_found()  # the account was deleted since
    nutrition = NutritionRepository(session, user_id)
    profile = await nutrition.locked_profile()
    proposal = await ProposalRepository(session, user_id).locked(proposal_id)
    if proposal is None:  # pragma: no cover - it goes only with the account
        raise not_found()
    _require_pending(proposal)
    goal = await active_weight_goal(session, user_id)
    if is_stale(proposal, profile, goal, local_today(now, ZoneInfo(user.timezone))):
        raise _refused(proposal, status.HTTP_409_CONFLICT, STALE)
    targets = stored_targets(proposal.payload)
    chosen = _chosen(proposal, targets, stored_target_reasons(proposal.reasons), selected)
    after = {targets[i].change.type: targets[i].change.after for i in chosen}
    await nutrition.set_targets(
        now,
        kcal_target=after.get("kcal_target_changed"),
        protein_target_g=after.get("protein_target_changed"),
    )
    proposal.status = ProposalStatus.APPROVED.value
    proposal.decided_at = now
    proposal.applied_changes = chosen
    return Approved(proposal, active=False)


async def _approve_program(
    session: AsyncSession,
    user_id: int,
    proposal_id: int,
    program_id: int,
    selected: Sequence[int] | None,
    now: datetime,
) -> Approved:
    """The changes become the program's next version."""
    proposals, programs = ProposalRepository(session, user_id), ProgramRepository(session, user_id)
    await programs.locked(program_id)
    proposal = await proposals.locked(proposal_id)
    tree = await programs.tree(program_id)
    if proposal is None or tree is None:
        raise not_found()  # the program was deleted since
    _require_pending(proposal)
    if tree.program.current_version != proposal.base_version:
        raise _refused(proposal, status.HTTP_409_CONFLICT, STALE)
    changes, reasons = stored_changes(proposal.payload), stored_reasons(proposal.reasons)
    chosen = _chosen(proposal, changes, reasons, selected)
    applied = {changes[i].reason for i in chosen}
    content = _content(
        proposal, snapshot_of(tree.program, tree.days), [changes[i].change for i in chosen]
    )
    await require_exercises(session, user_id, content)
    written = await programs.change(
        tree.program.id,
        content,
        source=ChangeSource.LLM if proposal.source == ProposalSource.LLM else ChangeSource.ENGINE,
        reason=version_reason(r for number, r in enumerate(reasons) if number in applied),
    )
    if written is None:  # pragma: no cover - the row is locked above
        raise not_found()
    proposal.status = ProposalStatus.APPROVED.value
    proposal.decided_at = now
    proposal.applied_version = written.version
    proposal.applied_changes = chosen
    return Approved(proposal, tree.program.active)


async def reject(
    session: AsyncSession, user_id: int, proposal_id: int, note: str | None, now: datetime
) -> Proposal:
    """The user's no, with their note. It takes no row but the proposal's, so a stale proposal can
    be rejected too."""
    proposal = await ProposalRepository(session, user_id).locked(proposal_id)
    if proposal is None:
        raise not_found()
    _require_pending(proposal)
    proposal.status = ProposalStatus.REJECTED.value
    proposal.decided_at = now
    proposal.note = note
    return proposal


def _refused(proposal: Proposal, status_code: int, outcome: str) -> HTTPException:
    log.info(
        "proposal_refused",
        user_id=proposal.user_id,
        proposal_id=proposal.id,
        status=status_code,
        outcome=outcome,
    )
    return HTTPException(status_code, outcome)


def _require_pending(proposal: Proposal) -> None:
    if proposal.status != ProposalStatus.PENDING:
        raise _refused(proposal, status.HTTP_409_CONFLICT, DECIDED)


def _chosen(
    proposal: Proposal,
    changes: Sequence[ProposedChange | ProposedTarget],
    reasons: Sequence[Reason | NutritionReason],
    selected: Sequence[int] | None,
) -> list[int]:
    """The selection in the order of the proposal, checked against what it holds."""
    if selected is None:
        return list(range(len(changes)))
    chosen = set(selected)
    if not chosen <= set(range(len(changes))):
        raise _refused(proposal, status.HTTP_422_UNPROCESSABLE_CONTENT, UNKNOWN_CHANGE)
    for number, reason in enumerate(reasons):
        group = {i for i, change in enumerate(changes) if change.reason == number}
        if reason.atomic and chosen & group and not group <= chosen:
            raise _refused(proposal, status.HTTP_422_UNPROCESSABLE_CONTENT, INCOMPLETE_GROUP)
    return sorted(chosen)


def _content(
    proposal: Proposal, base: ProgramSnapshot, changes: list[DiffEntry]
) -> ProgramSnapshot:
    """The program with exactly these changes: the diff from `base` to it is the selection, and
    the program routes would take it. No review and no draft proposes anything that fails this."""
    try:
        content = apply(base, changes)
        ProgramIn.model_validate(content.model_dump())
    except (NotApplicableError, ValidationError):
        content = None
    if content is None or diff(base, content) != changes:
        raise _refused(proposal, status.HTTP_422_UNPROCESSABLE_CONTENT, NOT_APPLICABLE)
    return content
