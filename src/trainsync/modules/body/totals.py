"""One value per day of steps and of active energy (P9.2, ADR 0049)."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from trainsync.modules.body.models import TotalKind


@dataclass(frozen=True, slots=True)
class DayTotal:
    """The value of `kind` on `day`, the date the phone wrote, as the phone worked it out."""

    kind: TotalKind
    day: date
    value: Decimal
