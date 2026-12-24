"""A value as a phone writes it, to the number that is stored (P9.2, ADR 0049).

A text or a number, with a point or a comma: both stand for the decimal sign. What can be read in
two ways is refused and not guessed.
"""

import re
from decimal import Decimal

from trainsync.modules.apple_health.kinds import UNITS, Kind, in_stored_unit, limit_of
from trainsync.modules.apple_health.schemas import ProblemCode
from trainsync.modules.body.keys import round_value
from trainsync.modules.body.models import TotalKind

_PLAIN = re.compile(r"[0-9]+(?:[.,][0-9]{1,20})?")
# 1,234 is 1234 or 1.234. A grouped number never starts with a 0.
_MAYBE_GROUPED = re.compile(r"[1-9][0-9]{0,2}[.,][0-9]{3}")


class UnusableLineError(Exception):
    """A line that is left out, and the first thing that is wrong with it. It holds nothing of the
    line, which can name a person's device."""

    def __init__(self, code: ProblemCode) -> None:
        super().__init__(code.value)
        self.code = code


def read_amount(kind: Kind, text: str, unit: str) -> Decimal:
    """The value of `kind` in the unit it is stored in, half up to 0.01, within the kind's limits.
    A day's total can come back as 0, which is no fault: the reader of the line leaves it out."""
    text, unit = text.strip(), unit.strip().casefold()
    if _PLAIN.fullmatch(text) is None:
        raise UnusableLineError(ProblemCode.VALUE)
    if kind in UNITS and unit not in UNITS[kind]:
        raise UnusableLineError(ProblemCode.UNIT if unit else ProblemCode.UNIT_MISSING)
    limit = limit_of(kind)
    if _MAYBE_GROUPED.fullmatch(text):
        grouped = Decimal(text.replace(",", "").replace(".", ""))
        if round_value(in_stored_unit(kind, grouped, unit)) < limit:
            raise UnusableLineError(ProblemCode.VALUE_TWO_READINGS)
    number = in_stored_unit(kind, Decimal(text.replace(",", ".")), unit)
    # Judged as it would be stored. Capped first: Python does not round a number of 100 digits.
    value = round_value(min(number, Decimal(limit)))
    if value >= limit or (value == 0 and not isinstance(kind, TotalKind)):
        raise UnusableLineError(ProblemCode.VALUE_RANGE)
    return value
