"""What fired as one proposal: the list of changes and the list of reasons that `proposals` stores
(P9.5, ADR 0045). Pure.

The changes are the diff between the program and the program with all of them made, in the diff's
own order: an approval computes that diff again and compares the two (`approval.py`).
"""

from collections.abc import Sequence
from decimal import Decimal

from trainsync.modules.proposals.apply import apply
from trainsync.modules.proposals.changes import (
    DeloadReason,
    LlmDraftReason,
    OverperformanceReason,
    ProposedChange,
    Reason,
    StalledLiftReason,
)
from trainsync.modules.proposals.minor import is_minor
from trainsync.modules.proposals.rules.values import Firing
from trainsync.modules.training.program_diff import DiffEntry, diff
from trainsync.modules.training.program_snapshot import ProgramSnapshot


class ConflictingFiringsError(Exception):
    """The changes of the firings are not the diff they make together: two of them change one
    thing, or one undoes another. The order of the rules lets neither happen."""


def build(
    base: ProgramSnapshot, firings: Sequence[Firing]
) -> tuple[list[ProposedChange], list[Reason]]:
    """Every change with its reason's place in the list of reasons and whether it is minor; two
    empty lists when nothing fired."""
    made_by: dict[DiffEntry, int] = {}
    for number, firing in enumerate(firings):
        for change in firing.changes:
            if change in made_by:
                raise ConflictingFiringsError
            made_by[change] = number
    entries = diff(base, apply(base, list(made_by)))
    if set(entries) != made_by.keys():
        raise ConflictingFiringsError
    reasons = [firing.reason for firing in firings]
    changes = [
        ProposedChange(
            change=entry,
            reason=made_by[entry],
            minor=_is_minor(entry, reasons[made_by[entry]]),
        )
        for entry in entries
    ]
    return changes, reasons


def _is_minor(change: DiffEntry, reason: Reason) -> bool:
    """Nothing of a draft is, not even a rest: nothing applies one without the user (ADR 0047)."""
    return not isinstance(reason, LlmDraftReason) and is_minor(change, working_kg(reason))


def working_kg(reason: Reason) -> Decimal | None:
    """The weight last lifted at the place, for the reasons that propose another one."""
    match reason:
        case DeloadReason() | OverperformanceReason() | LlmDraftReason():
            return reason.from_kg
        case StalledLiftReason():
            return reason.weight_kg
        case _:
            return None
