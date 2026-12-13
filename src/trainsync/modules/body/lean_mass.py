"""Lean mass, measured or derived on read (ADR 0042); a derived value is never stored. Pure.

For each body fat, in time order: the nearest weight within `WINDOW` (inclusive; a tie goes to the
earlier weight, then the lower id) gives `weight x (1 - body fat / 100)` at the weight's time,
unless a measured lean mass lies within `WINDOW` of that weight. A weight is paired once, with the
first body fat in time that chose it.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from trainsync.modules.body.keys import round_value

WINDOW = timedelta(seconds=300)
HUNDRED = Decimal(100)


@dataclass(frozen=True, slots=True)
class Sample:
    id: int
    measured_at: datetime
    value: Decimal


@dataclass(frozen=True, slots=True)
class LeanMass:
    measured_at: datetime
    value: Decimal
    derived: bool


def _within(a: datetime, b: datetime) -> bool:
    return abs(a - b) <= WINDOW


def _nearest(weights: Sequence[Sample], at: datetime) -> Sample | None:
    candidates = [w for w in weights if _within(w.measured_at, at)]
    return min(
        candidates, key=lambda w: (abs(w.measured_at - at), w.measured_at, w.id), default=None
    )


def lean_masses(
    weights: Sequence[Sample], body_fats: Sequence[Sample], measured: Sequence[Sample]
) -> list[LeanMass]:
    """The measured lean masses and the derived ones, by time (a measured one first on a tie)."""
    found = [LeanMass(m.measured_at, m.value, derived=False) for m in measured]
    paired: set[int] = set()
    for fat in sorted(body_fats, key=lambda f: (f.measured_at, f.id)):
        weight = _nearest(weights, fat.measured_at)
        if weight is None or weight.id in paired:
            continue
        paired.add(weight.id)
        if any(_within(m.measured_at, weight.measured_at) for m in measured):
            continue
        value = round_value(weight.value * (1 - fat.value / HUNDRED))
        found.append(LeanMass(weight.measured_at, value, derived=True))
    return sorted(found, key=lambda lm: (lm.measured_at, lm.derived))
