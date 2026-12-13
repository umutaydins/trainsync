"""P9.16, ADR 0042 (acceptance row 2): a day's value ranks its samples by source before time, and
`hevy` ranks lowest. A Hevy value counts only on a day without a sample of that kind from another
source, also when it stands later that day or at the same instant in a later row.

Two users in two zones (ADR 0035). Invented users and values only.
"""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, create_user, signed_in
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.body.daily import DailyValue
from trainsync.modules.body.models import MeasurementKind, MeasurementSource
from trainsync.modules.body.repository import BodyMeasurementRepository, DayValue

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
ISTANBUL = ZoneInfo("Europe/Istanbul")
LOS_ANGELES = ZoneInfo("America/Los_Angeles")
WEIGHT = MeasurementKind.WEIGHT
BODY_FAT = MeasurementKind.BODY_FAT_PCT
D1, D2, D3 = date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)
RANGE = {"from": "2026-12-01", "to": "2026-12-03"}


@pytest.fixture
async def app(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(integration_settings)
    app.state.clock = lambda: NOW
    async with LifespanManager(app):
        yield app


async def _hevy(
    sessionmaker: async_sessionmaker[AsyncSession],
    user: Account,
    zone: ZoneInfo,
    values: list[DayValue],
) -> None:
    async with sessionmaker.begin() as session:
        await BodyMeasurementRepository(session, user.id).replace_hevy_days(values, zone, "none")


async def _apple_health(
    sessionmaker: async_sessionmaker[AsyncSession],
    user: Account,
    kind: MeasurementKind,
    at: datetime,
    value: str,
) -> None:
    async with sessionmaker.begin() as session:
        await BodyMeasurementRepository(session, user.id).put_sample(
            kind, at, Decimal(value), MeasurementSource.APPLE_HEALTH, "Apple Health"
        )


async def _get(api: httpx.AsyncClient, path: str, **params: object) -> dict[str, Any]:
    response = await api.get(path, params=params)
    assert response.status_code == 200, response.text
    answer: dict[str, Any] = response.json()
    return answer


def _point(day: str, weight: float, trend: float) -> dict[str, Any]:
    return {"date": day, "weight_kg": weight, "trend_kg": trend}


async def test_another_source_s_weight_wins_over_hevy_s_in_the_trend_and_the_statistics(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com", timezone="Europe/Istanbul")
    bob = await create_user(sessionmaker, "bob@example.com", timezone="America/Los_Angeles")
    # D1: Apple Health at 07:00, five hours before Hevy's noon.
    await _apple_health(
        sessionmaker, alice, WEIGHT, datetime(2026, 12, 1, 7, 0, tzinfo=ISTANBUL), "80.0"
    )
    # D2: the web's or the bot's day entry, at noon, the instant Hevy's row stands at.
    async with signed_in(app, alice) as api:
        put = await api.put("/v1/training/body-metrics/2026-12-02", json={"weight_kg": 80.4})
        assert put.status_code == 200, put.text
    # Hevy's, written last (the later rows): D1 and D2 lose, D3 has no other weight.
    await _hevy(
        sessionmaker,
        alice,
        ISTANBUL,
        [
            DayValue(WEIGHT, D1, Decimal("81.0")),
            DayValue(WEIGHT, D2, Decimal("81.2")),
            DayValue(WEIGHT, D3, Decimal("81.5")),
        ],
    )
    await _hevy(sessionmaker, bob, LOS_ANGELES, [DayValue(WEIGHT, D1, Decimal("90.0"))])

    async with signed_in(app, alice) as api, signed_in(app, bob) as as_bob:
        trend = await _get(api, "/v1/body/trend", **RANGE)
        summary = await _get(api, "/v1/stats/summary", **RANGE)
        series = await _get(
            api, "/v1/stats/series", metric="weight_kg", period="custom", bucket="day", **RANGE
        )
        bob_trend = await _get(as_bob, "/v1/body/trend", **RANGE)

    # 80.0; 80.0 + 0.1 x 0.4 = 80.04; 80.04 + 0.1 x 1.46 = 80.186.
    assert trend["points"] == [
        _point("2026-12-01", 80.0, 80.0),
        _point("2026-12-02", 80.4, 80.04),
        _point("2026-12-03", 81.5, 80.19),
    ]
    assert (summary["body"]["first_kg"], summary["body"]["last_kg"]) == (80.0, 81.5)
    assert [p["value"] for p in series["points"]] == [80.0, 80.4, 81.5]
    assert bob_trend["points"] == [_point("2026-12-01", 90.0, 90.0)]


async def test_a_body_fat_from_another_source_wins_over_hevy_s(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com", timezone="Europe/Istanbul")
    bob = await create_user(sessionmaker, "bob@example.com", timezone="America/Los_Angeles")
    await _apple_health(
        sessionmaker, alice, BODY_FAT, datetime(2026, 12, 1, 7, 0, tzinfo=ISTANBUL), "20.0"
    )
    await _hevy(
        sessionmaker,
        alice,
        ISTANBUL,
        [DayValue(BODY_FAT, D1, Decimal("22.0")), DayValue(BODY_FAT, D2, Decimal("21.0"))],
    )
    await _hevy(sessionmaker, bob, LOS_ANGELES, [DayValue(BODY_FAT, D1, Decimal("25.0"))])
    await _apple_health(
        sessionmaker, bob, BODY_FAT, datetime(2026, 12, 2, 7, 0, tzinfo=LOS_ANGELES), "24.0"
    )

    async with sessionmaker() as session:
        alice_days = await BodyMeasurementRepository(session, alice.id).daily(BODY_FAT, ISTANBUL)
        bob_days = await BodyMeasurementRepository(session, bob.id).daily(BODY_FAT, LOS_ANGELES)

    assert alice_days == [DailyValue(D1, Decimal("20.00")), DailyValue(D2, Decimal("21.00"))]
    assert bob_days == [DailyValue(D1, Decimal("25.00")), DailyValue(D2, Decimal("24.00"))]
