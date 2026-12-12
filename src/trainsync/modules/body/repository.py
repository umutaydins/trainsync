"""Body measurements of one user (ADR 0035): samples, day entries and the values per local day."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import Select, delete, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.body.daily import DailyValue, daily_values
from trainsync.modules.body.keys import day_entry_values, sample_values
from trainsync.modules.body.models import BodyMeasurement, MeasurementKind, MeasurementSource

DEDUP_KEY = "uq_body_measurements_user_dedup_key"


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
