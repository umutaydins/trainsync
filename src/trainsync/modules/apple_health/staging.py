"""The staging file of an import (P9.3, ADR 0050): a SQLite file beside the upload, in the
import's own directory, which holds what the read found until it is written to PostgreSQL.

- The samples, in the order they were read. Two that differ only in their device have one key
  already (ADR 0042), and the database keeps one of them.
- The records of steps and active energy, keyed by themselves: a record that repeats another one
  exactly but for its device is one row, and counted as a repeat. Memory stays flat however large
  the file is; the disk holds about 24 bytes a record.
- The total of each day, worked out once the file has been read to its end: of each kind and
  local day, the source with the largest sum, rounded once (`docs/log/P9.3-brief.md`, point 8).

One thread uses it at a time: the read fills it in a thread of the worker, the writes read it in
the event loop after the read has ended.
"""

import sqlite3
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from itertools import groupby
from pathlib import Path
from types import TracebackType
from typing import Final, Self

from trainsync.modules.apple_health.export_xml import EXACT
from trainsync.modules.body.keys import round_value
from trainsync.modules.body.models import TOTAL_LIMITS, MeasurementKind, TotalKind
from trainsync.modules.body.repository import SampleValue
from trainsync.modules.body.totals import DayTotal

# Rows that are held before they go into the file in one statement: 2,000 hold about 0.5 MB, and
# 10,000 held 2 MB more at the peak of a read of 100k records (`docs/log/P9.3.md`, part 1).
STAGED_ROWS: Final = 2_000
# SQLite's page cache, in KiB (a negative `cache_size` is KiB): what the file may hold in memory.
CACHE_KIB: Final = 8_000

_TOTAL_KINDS: Final = tuple(TotalKind)
_SCHEMA: Final = """
PRAGMA journal_mode = OFF;
PRAGMA synchronous = OFF;
PRAGMA cache_size = -{cache};
CREATE TABLE samples (n INTEGER PRIMARY KEY, kind TEXT, at INTEGER, value TEXT, source TEXT);
CREATE TABLE records (
    kind INTEGER, day INTEGER, source INTEGER, start INTEGER, finish INTEGER, value TEXT,
    PRIMARY KEY (kind, day, source, start, finish, value)
) WITHOUT ROWID;
CREATE TABLE totals (kind INTEGER, day INTEGER, value TEXT, PRIMARY KEY (kind, day)) WITHOUT ROWID;
"""


@dataclass(frozen=True, slots=True)
class DaySums:
    """What the sums of days gave: days with a total per kind, and the records of the days whose
    largest sum is not above 0 or not below the kind's limit, which give no total."""

    days: dict[TotalKind, int]
    out_of_range: int


class Staging:
    """One import's staging file, made anew: a file of an earlier read is replaced."""

    def __init__(self, path: Path) -> None:
        path.unlink(missing_ok=True)
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._db.executescript(_SCHEMA.format(cache=CACHE_KIB))
        # One transaction for everything: the file has no journal, and nothing is rolled back.
        self._db.execute("BEGIN")
        self._samples: list[tuple[str, int, str, str | None]] = []
        self._records: list[tuple[int, int, int, int, int, str]] = []
        self.repeats = 0

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        if self._db.in_transaction:
            self._db.commit()
        self._db.close()

    def add_sample(
        self, kind: MeasurementKind, at: datetime, value: Decimal, source: str | None
    ) -> None:
        self._samples.append((kind.value, int(at.timestamp()), str(value), source))
        if len(self._samples) >= STAGED_ROWS:
            self._flush_samples()

    def add_record(
        self, kind: TotalKind, source: int, start: int, end: int, value: Decimal, day: int
    ) -> None:
        """A record of a total, its value in the stored unit and not rounded; `day` is the
        ordinal of its local day."""
        self._records.append((_TOTAL_KINDS.index(kind), day, source, start, end, str(value)))
        if len(self._records) >= STAGED_ROWS:
            self._flush_records()

    def flush(self) -> None:
        self._flush_samples()
        self._flush_records()

    def drop_samples(self) -> None:
        """Forgets every sample: what the file held cannot be trusted."""
        self._samples.clear()
        self._db.execute("DELETE FROM samples")

    def sum_days(self) -> DaySums:
        """The total of each kind and local day: the largest of the sums of its sources. The
        records come in the order of the table's key, so nothing is sorted and memory holds one
        source of one day."""
        self._flush_records()
        days: Counter[TotalKind] = Counter()
        out_of_range = 0
        totals: list[tuple[int, int, str]] = []
        rows = self._db.execute(
            "SELECT kind, day, source, value FROM records ORDER BY kind, day, source"
        )
        for (code, day), of_day in groupby(rows, key=lambda row: (row[0], row[1])):
            kind = _TOTAL_KINDS[code]
            largest, records = _largest_sum(of_day)
            limit = TOTAL_LIMITS[kind]
            value = round_value(min(largest, Decimal(limit)))
            if value == 0 or value >= limit:
                out_of_range += records
                continue
            days[kind] += 1
            totals.append((code, day, str(value)))
            if len(totals) >= STAGED_ROWS:
                self._put_totals(totals)
        self._put_totals(totals)
        return DaySums(dict(days), out_of_range)

    def samples(self, rows: int) -> Iterator[list[SampleValue]]:
        """The samples in the order they were read, `rows` at a time."""
        cursor = self._db.execute("SELECT kind, at, value, source FROM samples ORDER BY n")
        while batch := cursor.fetchmany(rows):
            yield [
                SampleValue(
                    MeasurementKind(kind), datetime.fromtimestamp(at, UTC), Decimal(value), source
                )
                for kind, at, value, source in batch
            ]

    def totals(self, rows: int) -> Iterator[list[DayTotal]]:
        """The totals of days, `rows` at a time."""
        cursor = self._db.execute("SELECT kind, day, value FROM totals ORDER BY kind, day")
        while batch := cursor.fetchmany(rows):
            yield [
                DayTotal(_TOTAL_KINDS[code], date.fromordinal(day), Decimal(value))
                for code, day, value in batch
            ]

    def _flush_samples(self) -> None:
        if self._samples:
            self._db.executemany(
                "INSERT INTO samples (kind, at, value, source) VALUES (?, ?, ?, ?)", self._samples
            )
            self._samples.clear()

    def _flush_records(self) -> None:
        if self._records:
            before = self._db.total_changes
            self._db.executemany(
                "INSERT OR IGNORE INTO records VALUES (?, ?, ?, ?, ?, ?)", self._records
            )
            self.repeats += len(self._records) - (self._db.total_changes - before)
            self._records.clear()

    def _put_totals(self, totals: list[tuple[int, int, str]]) -> None:
        self._db.executemany("INSERT INTO totals VALUES (?, ?, ?)", totals)
        totals.clear()


def _largest_sum(of_day: Iterator[tuple[int, int, int, str]]) -> tuple[Decimal, int]:
    """Of one day's records, ordered by source: the largest sum of one source, and how many
    records the day has."""
    largest = Decimal(0)
    records = 0
    for _, of_source in groupby(of_day, key=lambda row: row[2]):
        total = Decimal(0)
        for row in of_source:
            total = EXACT.add(total, Decimal(row[3]))
            records += 1
        largest = max(largest, total)
    return largest, records
