"""One value per day of steps and of active energy (P9.2, ADR 0049): worked out by the phone,
written under the source it came by, and read as the highest of the day. Nothing is added up."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from itertools import batched

from sqlalchemy import Boolean, func, literal_column, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.body.models import DailyTotal, TotalKind, TotalSource
from trainsync.modules.body.repository import UPSERT_ROWS


@dataclass(frozen=True, slots=True)
class DayTotal:
    """The value of `kind` on `day`, the date the phone wrote, as the phone worked it out."""

    kind: TotalKind
    day: date
    value: Decimal


@dataclass(frozen=True, slots=True)
class TotalsWritten:
    """What is missing from both counts brought nothing: it was not above the stored value."""

    inserted: int
    updated: int


class DailyTotalRepository:
    """The totals of one user (ADR 0035)."""

    def __init__(self, session: AsyncSession, user_id: int) -> None:
        self._session = session
        self._user_id = user_id

    async def put(
        self, totals: Sequence[DayTotal], source: TotalSource, now: datetime
    ) -> TotalsWritten:
        """Each total under `source`: a new one is inserted, one above the stored value takes its
        place, and any other changes nothing, since it is a part of the day. `totals` hold one
        value per kind and day: one statement cannot change a row twice.

        Takes no lock of its own. Two writers of the same rows in another order deadlock, so the
        caller first locks one row of the user that every such writer locks."""
        inserted = updated = 0
        for chunk in batched(totals, UPSERT_ROWS):
            stmt = insert(DailyTotal).values(
                [
                    {
                        "user_id": self._user_id,
                        "kind": total.kind.value,
                        "date": total.day,
                        "source": source.value,
                        "value": total.value,
                        "updated_at": now,
                    }
                    for total in chunk
                ]
            )
            stmt = stmt.on_conflict_do_update(
                constraint="pk_daily_totals",
                set_={"value": stmt.excluded.value, "updated_at": stmt.excluded.updated_at},
                where=DailyTotal.value < stmt.excluded.value,
            )
            # A row this statement inserted has xmax 0; a row the WHERE kept is not returned.
            fresh = literal_column("xmax = 0", Boolean)
            for was_inserted in await self._session.scalars(stmt.returning(fresh)):
                inserted += was_inserted
                updated += not was_inserted
        return TotalsWritten(inserted, updated)

    async def between(self, kind: TotalKind, start: date, end: date) -> list[DayTotal]:
        """The total of each day in `start`..`end` (inclusive) that has one, oldest first; the
        highest where several sources have one."""
        t = DailyTotal
        rows = await self._session.execute(
            select(t.date, func.max(t.value))
            .where(t.user_id == self._user_id, t.kind == kind.value, t.date.between(start, end))
            .group_by(t.date)
            .order_by(t.date)
        )
        return [DayTotal(kind, day, value) for day, value in rows.all()]
