"""The lines of text a Shortcut sends, to samples, totals of a day and problems (P9.2, ADR 0049).

One line per sample, `kind | value | unit | start date | source`; the source may be missing. A
line that cannot be used is left out and named by its number, and the others are read. Nothing
that comes back as a problem holds a word of a line: its source can name a person.
"""

import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from trainsync.modules.apple_health.amounts import UnusableLineError, read_amount
from trainsync.modules.apple_health.kinds import kind_named
from trainsync.modules.apple_health.schemas import PROBLEM_TEXTS, IngestProblem, ProblemCode
from trainsync.modules.body.models import TotalKind
from trainsync.modules.body.repository import SampleValue
from trainsync.modules.body.totals import DayTotal

MIN_PARTS = 4
SOURCE_NAME_CHARS = 100  # what `body_measurements.source_name` holds
# What is read of a name: 100 characters however they were sent, since none comes apart into more
# than four. The name can be as long as the body, and to put combining marks in order takes time
# with the square of their number.
SOURCE_NAME_READ = 4 * SOURCE_NAME_CHARS
# How a date is written. `fromisoformat` reads more: the week `2026-W42` as its Monday, a guess, and
# forms no phone is known to write.
DATE_FORM = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
FIRST_YEAR = 1900
ONE_DAY = timedelta(days=1)
# Where a day begins first. A plain day names no zone: it is too far ahead once it is so here.
FIRST_ZONE = timezone(timedelta(hours=14))


@dataclass(frozen=True, slots=True)
class LinesRead:
    """What the lines hold. Those that could be used (the sum of `by_kind`), the ignored and the
    refused ones add up to all of them."""

    samples: list[SampleValue]  # in the order of the lines, one that stands twice included
    totals: list[DayTotal]  # one per kind and day
    by_kind: dict[str, int]
    ignored: int
    refused: int
    problems: list[IngestProblem]


def lines_of(samples: str | list[str]) -> list[str]:
    """The lines of the body's field, one text or a list of them, without the blank ones: they
    have no number and count nowhere."""
    texts = [samples] if isinstance(samples, str) else samples
    return [line for text in texts for line in text.split("\n") if line.strip()]


def read_lines(lines: Sequence[str], now: datetime) -> LinesRead:
    """Every line of `lines_of`, its date judged at `now`."""
    samples: list[SampleValue] = []
    by_day: defaultdict[tuple[TotalKind, date], dict[int, DayTotal]] = defaultdict(dict)
    faults: dict[int, ProblemCode] = {}
    zeros = 0
    for number, line in enumerate(lines, start=1):
        try:
            entry = _read(line, now)
        except UnusableLineError as error:
            faults[number] = error.code
            continue
        if isinstance(entry, SampleValue):
            samples.append(entry)
        elif entry.value == 0:
            zeros += 1
        else:
            by_day[entry.kind, entry.day][number] = entry

    by_kind = Counter(sample.kind.value for sample in samples)
    totals: list[DayTotal] = []
    for (kind, _), sent in by_day.items():
        if len(set(sent.values())) > 1:  # none of them is known to be right, nothing is added up
            faults |= dict.fromkeys(sent, ProblemCode.SEVERAL_TOTALS)
        else:
            totals.append(next(iter(sent.values())))
            by_kind[kind.value] += len(sent)

    unknown = sum(code is ProblemCode.UNKNOWN_KIND for code in faults.values())
    return LinesRead(
        samples=samples,
        totals=totals,
        by_kind=dict(by_kind),
        ignored=zeros + unknown,
        refused=len(faults) - unknown,
        problems=_problems(faults) if lines else [_problem(ProblemCode.NO_SAMPLES, None, 0)],
    )


def source_name(text: str) -> str | None:
    """The name of a sample's source in its one form, since the name is part of the sample's key:
    Unicode NFC, one space for a run of white space, at most 100 characters. What PostgreSQL does
    not store (half a surrogate pair, a NUL) is left out, so that no name stops the other lines.
    Of a longer one the first 400 characters are read, not counting white space before them."""
    storable = text.encode(errors="ignore").decode().replace("\x00", "")
    name = " ".join(unicodedata.normalize("NFC", storable.lstrip()[:SOURCE_NAME_READ]).split())
    return name[:SOURCE_NAME_CHARS].rstrip() or None


def _read(line: str, now: datetime) -> SampleValue | DayTotal:
    """Raises for the first fault: parts, kind, the value and its unit, date."""
    parts = line.split("|", MIN_PARTS)  # a bar in the source's name is part of the name
    if len(parts) < MIN_PARTS:
        raise UnusableLineError(ProblemCode.PARTS)
    name, amount, unit, start = parts[:MIN_PARTS]
    kind = kind_named(name)
    if kind is None:
        raise UnusableLineError(ProblemCode.UNKNOWN_KIND)
    value = read_amount(kind, amount, unit)
    if isinstance(kind, TotalKind):
        begins = _moment(start) or _plain_day(start)
        return DayTotal(kind, _checked(begins, ProblemCode.DAY, now).date(), value)
    measured_at = _checked(_moment(start), ProblemCode.START_DATE, now)
    source = source_name(parts[MIN_PARTS]) if len(parts) > MIN_PARTS else None
    return SampleValue(kind, measured_at, value, source)


def _checked(start: datetime | None, missing: ProblemCode, now: datetime) -> datetime:
    if start is None:
        raise UnusableLineError(missing)
    if start.year < FIRST_YEAR or start > now + ONE_DAY:
        raise UnusableLineError(ProblemCode.DATE_RANGE)
    return start


def _moment(text: str) -> datetime | None:
    """ISO 8601 with a time and an offset, as the phone wrote it."""
    try:
        moment = datetime.fromisoformat(_dated(text))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def _plain_day(text: str) -> datetime | None:
    """`2026-10-18` as the moment that day begins somewhere."""
    try:
        return datetime.combine(date.fromisoformat(_dated(text)), time(), FIRST_ZONE)
    except ValueError:
        return None


def _dated(text: str) -> str:
    """The text without the white space around it. Raises `ValueError`, as `fromisoformat` does, if
    it does not begin with a date in that form."""
    stripped = text.strip()
    if DATE_FORM.match(stripped) is None:
        raise ValueError("no date")
    return stripped


def _problems(faults: dict[int, ProblemCode]) -> list[IngestProblem]:
    """One per code, in the order of their first lines."""
    numbers: dict[ProblemCode, list[int]] = {}
    for number in sorted(faults):
        numbers.setdefault(faults[number], []).append(number)
    return [_problem(code, its[0], len(its)) for code, its in numbers.items()]


def _problem(code: ProblemCode, line: int | None, lines: int) -> IngestProblem:
    return IngestProblem(code=code, line=line, lines=lines, text=PROBLEM_TEXTS[code])
