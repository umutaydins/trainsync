"""The XML of an Apple Health export (P9.3, ADR 0050), read as a stream by `pyexpat` with handlers
and no tree: its header with the DTD cut away before the parser sees it, a bound on what the
parser holds of one token and on the depth, and each `Record` of the seven types read straight
under `HealthData` to a sample, a record of a day's total, or the code it was left out for.

The file's values have rules of their own (`docs/research/apple-health-export-file.md`,
Implication 5): the point is always the decimal sign, a unit is matched with its case, a body fat
is a share, and nothing is rounded before a day's sum. The day of a record is the local day of its
moment in the account's time zone: the offset in the file is that of the export, not of the
measurement (Implication 6). Nothing that leaves this module holds a name, a value or a date.
"""

import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone, tzinfo
from decimal import Context, Decimal
from functools import lru_cache
from typing import Final, Protocol
from xml.parsers.expat import ExpatError, ParserCreate, errors

from trainsync.core.settings import MIB
from trainsync.modules.apple_health.export_zip import ExportFaultError
from trainsync.modules.apple_health.import_schemas import LeftOutCode
from trainsync.modules.apple_health.kinds import EXPORT_TYPES, EXPORT_UNITS, Kind, limit_of
from trainsync.modules.apple_health.lines import source_name
from trainsync.modules.apple_health.models import ImportFault
from trainsync.modules.body.keys import round_value
from trainsync.modules.body.models import MeasurementKind, TotalKind

# Where the root element has to start, from the file's first byte.
HEADER_BYTES: Final = MIB
# What the parser may hold and not have reported: one element, attribute, comment or instruction.
TOKEN_BYTES: Final = MIB
MAX_DEPTH: Final = 32
VALUE_CHARS: Final = 40
# Sources of steps and active energy in one file, and samples of one import.
MAX_SOURCES: Final = 1_000
MAX_SAMPLES: Final = 500_000
FIRST_DAY: Final = date(1900, 1, 1)

_ROOT: Final = b"<HealthData"
_DOCTYPE: Final = b"<!DOCTYPE"
_DUPLICATE_ATTRIBUTE: Final = errors.codes[errors.XML_ERROR_DUPLICATE_ATTRIBUTE]
_VALUE: Final = re.compile(r"[0-9]+(?:\.[0-9]+)?")
# `yyyy-MM-dd HH:mm:ss Z`, the offset without a colon, as every export writes it.
_DATE: Final = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2}) ([0-9]{2}):([0-9]{2}):([0-9]{2}) ([+-][0-9]{2})([0-9]{2})"
)
# Exact for a value of 40 digits times the factor of kJ (50 digits), and for their sums.
EXACT: Final = Context(prec=100)
# A source's name is read at most this long for the cache of names to numbers.
_CACHED_NAME_CHARS: Final = 400


class LeftOutError(Exception):
    """A record that is not stored, and the first thing that is wrong with it."""

    def __init__(self, code: LeftOutCode) -> None:
        super().__init__(code.value)
        self.code = code


def export_value(kind: Kind, text: str | None, unit: str | None) -> Decimal:
    """The record's value in the unit `kind` is stored in, not rounded."""
    if text is None:
        raise LeftOutError(LeftOutCode.NO_VALUE)
    if len(text) > VALUE_CHARS or _VALUE.fullmatch(text) is None:
        raise LeftOutError(LeftOutCode.VALUE_FORM)
    factor = EXPORT_UNITS[kind].get(unit or "")
    if factor is None:
        raise LeftOutError(LeftOutCode.UNIT)
    return EXACT.multiply(Decimal(text), factor)


def stored_value(kind: Kind, number: Decimal) -> Decimal:
    """`number` half up to 0.01, as it is stored, if it lies above 0 and below the kind's limit."""
    limit = limit_of(kind)
    # Capped first: a number of 40 digits does not round in the default context.
    value = round_value(min(number, Decimal(limit)))
    if value == 0 or value >= limit:
        raise LeftOutError(LeftOutCode.VALUE_RANGE)
    return value


def moment(text: str | None) -> datetime:
    """The moment a date of the file names, with the offset the file wrote."""
    found = _DATE.fullmatch(text or "")
    if found is None:
        raise LeftOutError(LeftOutCode.DATE_FORM)
    year, month, day, hour, minute, second, hours, minutes = found.groups()
    try:
        return datetime(
            int(year),
            int(month),
            int(day),
            int(hour),
            int(minute),
            int(second),
            tzinfo=_offset(hours, minutes),
        )
    except ValueError:
        raise LeftOutError(LeftOutCode.DATE_FORM) from None


@lru_cache(maxsize=64)
def _offset(hours: str, minutes: str) -> timezone:
    """Raises `ValueError` for minutes of an hour or more, and for an offset of a day or more."""
    if int(minutes) >= 60:
        raise ValueError("minutes")
    span = timedelta(hours=abs(int(hours)), minutes=int(minutes))
    return timezone(-span if hours.startswith("-") else span)


class Sink(Protocol):
    """Where the records that are read go (`staging.Staging`)."""

    def add_sample(
        self, kind: MeasurementKind, at: datetime, value: Decimal, source: str | None
    ) -> None: ...

    def add_record(
        self, kind: TotalKind, source: int, start: int, end: int, value: Decimal, day: int
    ) -> None: ...


class RecordReader:
    """The handlers of the parser: the depth, and every `Record` of the seven types straight under
    `HealthData`. A copy inside a `Correlation` and the sums of a `Workout` are deeper and are not
    read, nor is a record of another type; none of them counts anywhere."""

    def __init__(
        self, sink: Sink, zone: tzinfo, now: datetime, max_samples: int = MAX_SAMPLES
    ) -> None:
        self._sink = sink
        self._zone = zone
        self._last_day = now.astimezone(zone).date() + timedelta(days=1)
        self._max_samples = max_samples
        self._depth = 0
        self._sources: dict[str, int] = {}
        self._source_of: dict[str, int] = {}
        self.samples: Counter[MeasurementKind] = Counter()
        self.records: Counter[TotalKind] = Counter()
        self.left_out: Counter[LeftOutCode] = Counter()

    def start(self, name: str, attributes: dict[str, str]) -> None:
        self._depth += 1
        if self._depth > MAX_DEPTH:
            raise ExportFaultError(ImportFault.TOO_DEEP)
        if self._depth != 2 or name != "Record":
            return
        kind = EXPORT_TYPES.get(attributes.get("type", ""))
        if kind is None:
            return
        try:
            self._read(kind, attributes)
        except LeftOutError as left:
            self.left_out[left.code] += 1

    def end(self, name: str) -> None:
        self._depth -= 1

    def _read(self, kind: Kind, attributes: dict[str, str]) -> None:
        """Raises for the first fault: the value and its unit, the dates, the day, then what
        bounds the kind."""
        number = export_value(kind, attributes.get("value"), attributes.get("unit"))
        start = moment(attributes.get("startDate"))
        if isinstance(kind, MeasurementKind):
            self._day(start)
            value = stored_value(kind, number)
            if self.samples.total() >= self._max_samples:
                raise LeftOutError(LeftOutCode.TOO_MANY_SAMPLES)
            self._sink.add_sample(kind, start, value, source_name(attributes.get("sourceName", "")))
            self.samples[kind] += 1
            return
        end = moment(attributes.get("endDate"))
        day = self._day(start)
        source = self._source(attributes.get("sourceName", ""))
        self._sink.add_record(
            kind, source, int(start.timestamp()), int(end.timestamp()), number, day.toordinal()
        )
        self.records[kind] += 1

    def _day(self, start: datetime) -> date:
        """The local day of `start` in the account's zone, from 1900-01-01 to the day after the
        account's today."""
        try:
            day = start.astimezone(self._zone).date()
        except OverflowError:
            raise LeftOutError(LeftOutCode.DATE_RANGE) from None
        if not FIRST_DAY <= day <= self._last_day:
            raise LeftOutError(LeftOutCode.DATE_RANGE)
        return day

    def _source(self, raw: str) -> int:
        """The number of a source of totals, by its name in its one form (`source_name`). Names
        of up to 400 characters are kept as they came, to spare the form for the next record."""
        number = self._source_of.get(raw)
        if number is not None:
            return number
        name = source_name(raw) or ""
        number = self._sources.get(name)
        if number is None:
            if len(self._sources) >= MAX_SOURCES:
                raise LeftOutError(LeftOutCode.TOO_MANY_SOURCES)
            number = self._sources[name] = len(self._sources)
        if len(raw) <= _CACHED_NAME_CHARS and len(self._source_of) < 4 * MAX_SOURCES:
            self._source_of[raw] = number
        return number


class ExportParser:
    """Feeds the bytes of the XML to `pyexpat`: until the root element starts, they are held, and
    what stands from `<!DOCTYPE` to it is cut away, so that neither a broken DTD (iOS 16.0 and
    16.1) nor any entity reaches the parser; then every byte as it comes. After each piece, what
    the parser holds and has not reported is measured by its own byte index."""

    def __init__(self, records: RecordReader) -> None:
        self._parser = ParserCreate()
        self._parser.StartElementHandler = records.start
        self._parser.EndElementHandler = records.end
        self._head: bytearray | None = bytearray()
        self._fed = 0

    def feed(self, data: bytes) -> None:
        if self._head is not None:
            self._head += data
            at = self._head.find(_ROOT)
            if at < 0:
                if len(self._head) >= HEADER_BYTES + len(_ROOT):
                    raise ExportFaultError(ImportFault.NO_HEALTH_DATA)
                return
            if at > HEADER_BYTES:
                raise ExportFaultError(ImportFault.NO_HEALTH_DATA)
            data = bytes(cut_doctype(self._head, at))
            self._head = None
        self._parse(data, final=False)

    def close(self) -> None:
        """The end of the file: a root element that never started, or one that did not end, is
        refused."""
        if self._head is not None:
            raise ExportFaultError(ImportFault.NO_HEALTH_DATA)
        self._parse(b"", final=True)

    def _parse(self, data: bytes, *, final: bool) -> None:
        try:
            self._parser.Parse(data, final)
        except ExpatError as error:
            fault = ImportFault.DAMAGED_IOS16 if error.code == _DUPLICATE_ATTRIBUTE else None
            raise ExportFaultError(fault or ImportFault.DAMAGED) from None
        self._fed += len(data)
        if self._fed - max(self._parser.CurrentByteIndex, 0) > TOKEN_BYTES:
            raise ExportFaultError(ImportFault.TOKEN_TOO_LONG)


def cut_doctype(head: bytearray, root: int) -> bytearray:
    """`head` without what stands from `<!DOCTYPE` to the root element at `root`."""
    doctype = head.find(_DOCTYPE, 0, root)
    return head if doctype < 0 else head[:doctype] + head[root:]
