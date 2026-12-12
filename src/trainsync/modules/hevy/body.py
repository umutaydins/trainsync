"""Hevy body measurements (P9.16; ADR 0040, "Body measurements").

Hevy keeps one entry per date (`GET /v1/body_measurements`, 10 a page, no "since"). The read runs
at low priority, so the budget stops it at 80 % of a window, with no session open while Hevy
answers. Until one read of every page has finished (`hevy_connections.body_synced_at` is null) a
run reads every page. Later runs check page 1: while its dates fall strictly, the list is taken
as newest first and the run reads the newest `HEVY_BODY_PAGES` pages; otherwise every page. That
Hevy's list runs newest first is not known (ADR 0040; an owner check at P9.19): a run that does
not see it reads everything.

Of an entry only `weight_kg`, `fat_percent` and `lean_mass_kg` are read, each into one row per
date and kind at noon of that date in the user's zone (`body.keys.hevy_entry_values`); the value
is not in the key, so a value changed at Hevy updates its row. A null, or a value the table
cannot hold (not above 0, not below the kind's limit, not finite), is no value: its row goes.

What a run's read no longer holds goes, within what it read: after a read of every page every Hevy
row of the user that it lacks; after a newest read those from local midnight of the oldest date it
read on, only while the dates fall strictly over every entry it read (page 1's order says nothing of
later pages: a back-dated entry there would move the bound to its date), else none (P9.16's QA
finding 1, closed in P9.17). Warning: Hevy pages by position, so an entry deleted at Hevy while a
run pages through the list moves the rest one place forward, and the entry at that page boundary is
not seen. Its rows are removed and come back with the next read that holds it (A4 of
docs/log/P9.16-brief.md).

The write takes the user's connection first (`lock_live`): one user's Hevy writers take turns,
and a disconnect waits for it (ADR 0040).
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from itertools import pairwise
from zoneinfo import ZoneInfo

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.models import BodyMeasurement, BodyMeasurementsPage
from trainsync.modules.auth.models import User
from trainsync.modules.body.keys import round_value
from trainsync.modules.body.models import KIND_LIMITS, MeasurementKind
from trainsync.modules.body.repository import (
    BodyMeasurementRepository,
    DayValue,
    HevyDaysWritten,
    HevyRemoval,
)
from trainsync.modules.hevy.access import HevyAccess
from trainsync.modules.hevy.models import HevyStatus
from trainsync.modules.hevy.repository import HevyConnectionRepository

# The `kind` label of `hevy_sync_total`.
BODY = "body"
# Hevy's fields that are read, and the kind each becomes; circumferences and the picture are not.
HEVY_FIELDS: dict[str, MeasurementKind] = {
    "weight_kg": MeasurementKind.WEIGHT,
    "fat_percent": MeasurementKind.BODY_FAT_PCT,
    "lean_mass_kg": MeasurementKind.LEAN_MASS_KG,
}
# A run never reads more pages than this (10,000 entries), whatever `page_count` says.
BODY_MAX_PAGES = 1000


@dataclass(frozen=True, slots=True)
class BodyRead:
    """What one run read: every entry of the pages, in the order Hevy gave them."""

    full: bool  # no read of every page had finished before
    newest_first: bool  # the dates of page 1 fall strictly
    pages: int
    page_count: int  # Hevy's, on the last page read
    entries: list[BodyMeasurement]

    @property
    def every_page(self) -> bool:
        return self.pages >= self.page_count

    @property
    def read(self) -> str:
        """`all` for a read of every page, `newest` for the newest pages only."""
        return "all" if self.full or not self.newest_first else "newest"

    @property
    def removal(self) -> HevyRemoval:
        """What the write may remove of what the read lacks (A4): every Hevy row after a read of
        every page; from the oldest date read on after any other read, only while the dates fall
        strictly over every entry read (the oldest is then the last); nothing otherwise, since
        the oldest date bounds nothing then: a newest read whose later pages hold an earlier
        date, or a read in another order that stopped at `BODY_MAX_PAGES`."""
        if self.every_page:
            return "all"
        if self.entries and newest_first(self.entries):
            return self.entries[-1].date
        return "none"


@dataclass(frozen=True, slots=True)
class DayValues:
    values: list[DayValue]  # one per kind and date
    skipped: int  # values that cannot be stored (A5)
    entries: int  # dates read


def newest_first(entries: Sequence[BodyMeasurement]) -> bool:
    """Whether the dates fall strictly from the first entry to the last (true for 0 or 1)."""
    return all(earlier.date > later.date for earlier, later in pairwise(entries))


def day_values(entries: Sequence[BodyMeasurement]) -> DayValues:
    """The values to store, per date and kind. An entry read twice (the list moved between two
    pages) counts once, as first read."""
    by_date: dict[date, BodyMeasurement] = {}
    for entry in entries:
        by_date.setdefault(entry.date, entry)
    values: list[DayValue] = []
    skipped = 0
    for day, entry in by_date.items():
        for name, kind in HEVY_FIELDS.items():
            raw: float | None = getattr(entry, name)
            if raw is None:
                continue
            value = _storable(raw, kind)
            if value is None:
                skipped += 1
            else:
                values.append(DayValue(kind, day, value))
    return DayValues(values, skipped, len(by_date))


def _storable(raw: float, kind: MeasurementKind) -> Decimal | None:
    """`raw` rounded half up to 0.01, while the table's check holds it."""
    limit = KIND_LIMITS[kind]
    if not 0 < raw < limit:  # also NaN and infinity, before `Decimal` sees them
        return None
    value = round_value(Decimal(str(raw)))
    return value if 0 < value < limit else None


def _page(number: int) -> Callable[[HevyClient, SecretStr], Awaitable[BodyMeasurementsPage]]:
    async def request(hevy: HevyClient, key: SecretStr) -> BodyMeasurementsPage:
        return await hevy.body_measurements(key, number, priority="low")

    return request


async def read_body(
    sessionmaker: async_sessionmaker[AsyncSession], access: HevyAccess, user_id: int, pages: int
) -> BodyRead | None:
    """The user's entries: every page while no read of every page has finished or page 1 is not
    newest first, else the newest `pages` pages. `None` when there is no connection or it is
    being removed: nothing is called.

    Raises `HevyPausedError` and the client's `HevyRateLimited`, `HevyCircuitOpen` and
    `HevyUnavailable`: the job pauses or defers on them, with nothing written."""
    async with sessionmaker() as session:
        connection = await HevyConnectionRepository(session, user_id).get()
        if connection is None or connection.status == HevyStatus.DISCONNECTING:
            return None
        full = connection.body_synced_at is None
    first = await access.call(user_id, _page(1))
    ordered = newest_first(first.body_measurements)
    entries = list(first.body_measurements)
    number, page_count = 1, first.page_count
    while number < min(_last_page(full, ordered, pages, page_count), BODY_MAX_PAGES):
        number += 1
        page = await access.call(user_id, _page(number))
        page_count = page.page_count
        entries.extend(page.body_measurements)
    return BodyRead(full, ordered, number, page_count, entries)


def _last_page(full: bool, ordered: bool, pages: int, page_count: int) -> int:
    return page_count if full or not ordered else min(pages, page_count)


async def store_body(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    values: Sequence[DayValue],
    remove: HevyRemoval,
    now: datetime,
) -> HevyDaysWritten | None:
    """Write the values in one transaction, the user's connection held exclusively first; then
    the user's zone, the rows, the removal and `body_synced_at`. `None` when there is no
    connection or it is being removed: nothing is written."""
    async with sessionmaker.begin() as session:
        connections = HevyConnectionRepository(session, user_id)
        if not await connections.lock_live():
            return None
        zone = await session.scalar(select(User.timezone).where(User.id == user_id))
        if zone is None:  # pragma: no cover - a connection belongs to a user
            raise LookupError("user")
        body = BodyMeasurementRepository(session, user_id)
        written = await body.replace_hevy_days(values, ZoneInfo(zone), remove)
        await connections.store_body_synced(now)
    return written
