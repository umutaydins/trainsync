"""Body measurements of one user (ADR 0035): day entries and the values per local day."""

from datetime import date
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.body.daily import DailyValue, daily_values
from trainsync.modules.body.keys import day_entry_values
from trainsync.modules.body.models import BodyMeasurement, MeasurementKind, MeasurementSource

DEDUP_KEY = "uq_body_measurements_user_dedup_key"


class BodyMeasurementRepository:
    def __init__(self, session: AsyncSession, user_id: int) -> None:
        self._session = session
        self._user_id = user_id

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
