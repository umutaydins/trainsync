"""A user's body measurements as plain values, and fake_hevy's control route for body
measurements, for the Hevy body tests (P9.16)."""

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.modules.body.models import BodyMeasurement


async def body_rows_of(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int
) -> list[dict[str, object]]:
    """Every row of the user's in `body_measurements`, every column, by id: equal before and
    after means no row changed."""
    table = BodyMeasurement.__table__
    async with sessionmaker() as session:
        rows = await session.execute(
            select(table).where(table.c.user_id == user_id).order_by(table.c.id)
        )
        return [dict(row) for row in rows.mappings()]


async def change_body(fake: httpx.AsyncClient, **change: object) -> None:
    """`POST /_control/body_measurements`: the user puts, deletes or clears entries in the Hevy
    app (`action`, `account`, `date`, `weight_kg`, `fat_percent`, `lean_mass_kg`)."""
    answer = await fake.post("/_control/body_measurements", json=change)
    assert answer.status_code == 200, answer.text
