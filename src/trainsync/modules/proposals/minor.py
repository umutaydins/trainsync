"""Which changes the weekly review may apply without asking (P9.5, ADR 0045, "Auto-apply")."""

from decimal import Decimal

from trainsync.modules.training.program_diff import DiffEntry, RestChanged, WeightChanged

MINOR_SHARE = Decimal("0.05")


def is_minor(change: DiffEntry, working_kg: Decimal | None) -> bool:
    """A rest, or a weight within 5 % of the working weight: the weight last lifted at that place,
    which the reason holds, not the start weight the change replaces. Without one, or at 0, no
    weight is minor."""
    if isinstance(change, RestChanged):
        return True
    if not isinstance(change, WeightChanged) or change.after is None or not working_kg:
        return False
    return abs(change.after - working_kg) <= working_kg * MINOR_SHARE
