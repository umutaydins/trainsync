"""Body measurements of one user (ADR 0035): samples, day entries, Hevy's values per date and the
values per local day."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from itertools import batched
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import Boolean, Select, all_, bindparam, delete, literal_column, or_, select, tuple_
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.body.daily import DailyValue, daily_values, day_start
from trainsync.modules.body.keys import day_entry_values, hevy_entry_values, sample_values
from trainsync.modules.body.models import BodyMeasurement, MeasurementKind, MeasurementSource

DEDUP_KEY = "uq_body_measurements_user_dedup_key"
# Rows of one upsert: 8 parameters a row, and asyncpg takes at most 32,767 a statement.
UPSERT_ROWS = 1_000

# Which of the user's Hevy rows that a write's values lack it removes: every one, those from
# local midnight of a date on, or none.
type HevyRemoval = Literal["all", "none"] | date


@dataclass(frozen=True, slots=True)
class SampleValue:
    """One sample of a device, before it is stored."""

    kind: MeasurementKind
    measured_at: datetime
    value: Decimal
    source_name: str | None


@dataclass(frozen=True, slots=True)
class DayValue:
    """A provider's value of `kind` on a local date (Hevy keeps one per date)."""

    kind: MeasurementKind
    day: date
    value: Decimal


@dataclass(frozen=True, slots=True)
class HevyDaysWritten:
    inserted: int
    updated: int
    unchanged: int  # an equal value at the same time: nothing written
    deleted: int


@dataclass(frozen=True, slots=True)
class MeasurementKeyset:
    """Where a page of `page` ends: newest first by `measured_at`, then `id`."""

    measured_at: datetime
    id: int


class BodyMeasurementRepository:
    def __init__(self, session: AsyncSession, user_id: int) -> None:
        self._session = session
        self._user_id = user_id

    def _mine(self) -> Select[BodyMeasurement]:
        return select(BodyMeasurement).where(BodyMeasurement.user_id == self._user_id)

    async def put_sample(
        self,
        kind: MeasurementKind,
        measured_at: datetime,
        value: Decimal,
        source: MeasurementSource,
        source_name: str | None = None,
    ) -> tuple[BodyMeasurement, bool]:
        """One sample, unique per user by its sample key: inserted (True), or the stored row when
        the same sample was written before (False; nothing is written then)."""
        values = sample_values(self._user_id, kind, measured_at, value, source, source_name)
        stmt = (
            insert(BodyMeasurement)
            .values(**values)
            .on_conflict_do_nothing(constraint=DEDUP_KEY)
            .returning(BodyMeasurement)
        )
        inserted = (await self._session.scalars(stmt)).one_or_none()
        if inserted is not None:
            return inserted, True
        stored = self._mine().where(BodyMeasurement.dedup_key == values["dedup_key"])
        return (await self._session.scalars(stored)).one(), False

    async def put_samples(self, samples: Sequence[SampleValue], source: MeasurementSource) -> int:
        """Samples of a device, each unique per user by its sample key: inserted, or nothing where
        the user has it, also where it stands twice in `samples`. The number inserted.

        Takes no lock of its own. Two writers of the same samples in another order deadlock, so
        the caller first locks one row of the user that every such writer locks."""
        rows = [
            sample_values(self._user_id, s.kind, s.measured_at, s.value, source, s.source_name)
            for s in samples
        ]
        inserted = 0
        for chunk in batched(rows, UPSERT_ROWS):
            stmt = (
                insert(BodyMeasurement)
                .values(list(chunk))
                .on_conflict_do_nothing(constraint=DEDUP_KEY)
            )
            ids = await self._session.scalars(stmt.returning(BodyMeasurement.id))
            inserted += len(ids.all())
        return inserted

    async def put_day_entry(
        self,
        kind: MeasurementKind,
        day: date,
        value: Decimal,
        source: MeasurementSource,
        zone: ZoneInfo,
    ) -> BodyMeasurement:
        """The value of `kind` on the local `day`: one row per user, kind and date; the next
        writer replaces value, source and time (the last writer wins)."""
        stmt = insert(BodyMeasurement).values(
            **day_entry_values(self._user_id, kind, day, value, source, zone)
        )
        stmt = stmt.on_conflict_do_update(
            constraint=DEDUP_KEY,
            set_={
                "value": stmt.excluded.value,
                "source": stmt.excluded.source,
                "measured_at": stmt.excluded.measured_at,
            },
        )
        returning = stmt.returning(BodyMeasurement).execution_options(populate_existing=True)
        return (await self._session.scalars(returning)).one()

    async def replace_hevy_days(
        self, values: Sequence[DayValue], zone: ZoneInfo, remove: HevyRemoval
    ) -> HevyDaysWritten:
        """The user's Hevy rows from `values`, each at noon of its date in `zone`: a new one
        inserted, a changed value or time updated, an equal one left alone (no write, so no new
        data version). Then the user's Hevy rows that `values` lack go, within `remove`.
        `values` hold one value per kind and date: one statement cannot change a row twice."""
        rows = [hevy_entry_values(self._user_id, v.kind, v.day, v.value, zone) for v in values]
        inserted = updated = 0
        for chunk in batched(rows, UPSERT_ROWS):
            stmt = insert(BodyMeasurement).values(list(chunk))
            stmt = stmt.on_conflict_do_update(
                constraint=DEDUP_KEY,
                set_={"value": stmt.excluded.value, "measured_at": stmt.excluded.measured_at},
                where=or_(
                    BodyMeasurement.value.is_distinct_from(stmt.excluded.value),
                    BodyMeasurement.measured_at.is_distinct_from(stmt.excluded.measured_at),
                ),
            )
            # A row this statement inserted has xmax 0; a row the WHERE kept is not returned.
            fresh = literal_column("xmax = 0", Boolean)
            for was_inserted in await self._session.scalars(stmt.returning(fresh)):
                inserted += was_inserted
                updated += not was_inserted
        deleted = 0
        if remove != "none":
            deleted = await self._remove_hevy([str(r["dedup_key"]) for r in rows], zone, remove)
        return HevyDaysWritten(inserted, updated, len(rows) - inserted - updated, deleted)

    async def _remove_hevy(
        self, kept: list[str], zone: ZoneInfo, remove: Literal["all"] | date
    ) -> int:
        """The user's Hevy rows whose key is not in `kept`: every one, or those from local
        midnight of the date `remove` on; the number deleted."""
        m = BodyMeasurement
        keys = bindparam("kept", kept, type_=ARRAY(m.dedup_key.type))
        stmt = delete(m).where(
            m.user_id == self._user_id,
            m.source == MeasurementSource.HEVY.value,
            m.dedup_key != all_(keys),
        )
        if isinstance(remove, date):
            stmt = stmt.where(m.measured_at >= day_start(remove, zone))
        result = await self._session.execute(stmt.returning(m.id))
        return len(result.all())

    async def delete_source(self, source: MeasurementSource) -> int:
        """Every row of the user from `source` (a disconnect's); the number deleted."""
        result = await self._session.execute(
            delete(BodyMeasurement)
            .where(BodyMeasurement.user_id == self._user_id, BodyMeasurement.source == source.value)
            .returning(BodyMeasurement.id)
        )
        return len(result.all())

    async def page(
        self,
        kind: MeasurementKind | None,
        start: datetime | None,
        end: datetime | None,
        limit: int,
        after: MeasurementKeyset | None = None,
    ) -> list[BodyMeasurement]:
        """Rows with `start <= measured_at < end` (open ends allowed), newest first, after the
        keyset of the previous page."""
        m = BodyMeasurement
        stmt = self._mine().order_by(m.measured_at.desc(), m.id.desc())
        if kind is not None:
            stmt = stmt.where(m.kind == kind.value)
        if start is not None:
            stmt = stmt.where(m.measured_at >= start)
        if end is not None:
            stmt = stmt.where(m.measured_at < end)
        if after is not None:
            stmt = stmt.where(tuple_(m.measured_at, m.id) < tuple_(after.measured_at, after.id))
        return list(await self._session.scalars(stmt.limit(limit)))

    async def between(
        self, kinds: Sequence[MeasurementKind], start: datetime, end: datetime
    ) -> list[BodyMeasurement]:
        """Rows of `kinds` with `start <= measured_at <= end`, by time, then id."""
        m = BodyMeasurement
        stmt = (
            self._mine()
            .where(m.kind.in_([k.value for k in kinds]), m.measured_at.between(start, end))
            .order_by(m.measured_at, m.id)
        )
        return list(await self._session.scalars(stmt))

    async def delete(self, measurement_id: int) -> bool:
        """False when the caller has no row of that id (another user's row included)."""
        result = await self._session.execute(
            delete(BodyMeasurement)
            .where(BodyMeasurement.id == measurement_id, BodyMeasurement.user_id == self._user_id)
            .returning(BodyMeasurement.id)
        )
        return result.scalar_one_or_none() is not None

    async def daily(
        self,
        kind: MeasurementKind,
        zone: ZoneInfo,
        start: date | None = None,
        end: date | None = None,
    ) -> list[DailyValue]:
        """The value of each local day in `start`..`end` (inclusive, open ends allowed) that has
        one, oldest first."""
        rows = await self._session.execute(daily_values(self._user_id, kind, zone, start, end))
        return [DailyValue(day, value) for day, value in rows.all()]

    async def latest_daily(
        self, kind: MeasurementKind, zone: ZoneInfo, on_or_before: date | None = None
    ) -> DailyValue | None:
        """The value of the last local day on or before `on_or_before` that has one."""
        stmt = daily_values(self._user_id, kind, zone, end=on_or_before, newest_first=True)
        row = (await self._session.execute(stmt.limit(1))).first()
        return DailyValue(row[0], row[1]) if row is not None else None
