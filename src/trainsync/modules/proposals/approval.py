"""Deciding a proposal: all of its changes or a selection as one version of the program, or a
rejection, which changes nothing in it (P9.5, ADR 0045).

Locks: the program row, then the proposal's, then the program's content, in every transaction that
writes both. The checks run under them, so an approval never writes over a version it has not seen
and a proposal is decided once.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from fastapi import HTTPException, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.core.logging import get_logger
from trainsync.modules.proposals.apply import NotApplicableError, apply
from trainsync.modules.proposals.changes import (
    ProposedChange,
    Reason,
    stored_changes,
    stored_reasons,
)
from trainsync.modules.proposals.models import Proposal, ProposalStatus
from trainsync.modules.proposals.repository import ProposalRepository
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
    active: bool  # its program is the user's active one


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
    """Write the selected changes, or all of them for None, as the program's next version, and
    record it on the proposal. Raises the route's refusal before anything is written."""
    proposals, programs = ProposalRepository(session, user_id), ProgramRepository(session, user_id)
    found = await proposals.get(proposal_id)
    if found is None or found.program_id is None:  # only another `kind` has no program (P9.6)
        raise not_found()
    await programs.locked(found.program_id)
    proposal = await proposals.locked(proposal_id)
    tree = await programs.tree(found.program_id)
    if proposal is None or tree is None:
        raise not_found()  # the program was deleted since
    _require_pending(proposal)
    if tree.program.current_version != proposal.base_version:
        raise _refused(proposal, status.HTTP_409_CONFLICT, STALE)
    changes, reasons = stored_changes(proposal.payload), stored_reasons(proposal.reasons)
    chosen = _chosen(proposal, changes, reasons, selected)
    content = _content(
        proposal, snapshot_of(tree.program, tree.days), [changes[i].change for i in chosen]
    )
    await require_exercises(session, user_id, content)
    written = await programs.change(
        tree.program.id,
        content,
        source=ChangeSource.ENGINE,
        reason=_rules(reasons, {changes[i].reason for i in chosen}),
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
    """The user's no, with their note. It takes no program row, so a stale proposal can be
    rejected too."""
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
    changes: Sequence[ProposedChange],
    reasons: Sequence[Reason],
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
    the program routes would take it. The weekly review proposes nothing that fails this."""
    try:
        content = apply(base, changes)
        ProgramIn.model_validate(content.model_dump())
    except (NotApplicableError, ValidationError):
        content = None
    if content is None or diff(base, content) != changes:
        raise _refused(proposal, status.HTTP_422_UNPROCESSABLE_CONTENT, NOT_APPLICABLE)
    return content


def _rules(reasons: Sequence[Reason], numbers: set[int]) -> str:
    """The version's reason (ADR 0045): the rules of the applied changes, each once, in order."""
    return ", ".join(dict.fromkeys(r.rule for i, r in enumerate(reasons) if i in numbers))
