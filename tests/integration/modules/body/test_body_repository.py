"""P9.1, ADR 0042: day entries and a day's value, per user and in the user's zone.

A day entry (the web's and the bot's `PUT /v1/training/body-metrics/{day}`, the check-in's
weight) is one row per user, kind and local date: the next writer replaces it. A day's value is
the latest sample of that local day. Invented users and weights only.
"""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import OWNER_ID, create_user, signed_in
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.body.daily import DailyValue
from trainsync.modules.body.keys import day_key, sample_key
from trainsync.modules.body.models import BodyMeasurement, MeasurementKind, MeasurementSource
from trainsync.modules.body.repository import BodyMeasurementRepository

NOW = datetime(2026, 10, 21, 9, 0, tzinfo=UTC)
WEIGHT = MeasurementKind.WEIGHT
UTC_ZONE = ZoneInfo("UTC")
ISTANBUL = ZoneInfo("Europe/Istanbul")
LOS_ANGELES = ZoneInfo("America/Los_Angeles")


@pytest.fixture
async def app(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(integration_settings)
    app.state.clock = lambda: NOW
    async with LifespanManager(app):
        yield app


async def _rows(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int
) -> list[tuple[datetime, str, Decimal, str, str | None, str]]:
    async with sessionmaker() as session:
        rows = await session.execute(
            select(
                BodyMeasurement.measured_at,
                BodyMeasurement.kind,
                BodyMeasurement.value,
                BodyMeasurement.source,
                BodyMeasurement.source_name,
                BodyMeasurement.dedup_key,
            )
            .where(BodyMeasurement.user_id == user_id)
            .order_by(BodyMeasurement.id)
        )
        return [tuple(r) for r in rows.all()]  # type: ignore[misc]


async def test_a_day_entry_is_replaced_by_the_next_one(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    """The bot's or the web's weight twice, then the check-in's: one row, the last writer's."""
    alice = await create_user(sessionmaker, "alice@example.com", timezone="Europe/Istanbul")
    bob = await create_user(sessionmaker, "bob@example.com", timezone="America/Los_Angeles")
    async with signed_in(app, alice) as api_a, signed_in(app, bob) as api_b:
        for kg in (78.4, 78.2):
            put = await api_a.put("/v1/training/body-metrics/2026-10-18", json={"weight_kg": kg})
            assert put.json() == {"date": "2026-10-18", "weight_kg": kg}
        bob_put = await api_b.put("/v1/training/body-metrics/2026-10-18", json={"weight_kg": 91.0})
        assert bob_put.status_code == 200
        checkin = await api_a.put(
            "/v1/checkins/2026-10-18", json={"status": "done", "body_weight_kg": 78.0}
        )
        assert checkin.status_code == 201, checkin.text
        listed_a = (await api_a.get("/v1/training/body-metrics")).json()
        listed_b = (await api_b.get("/v1/training/body-metrics")).json()

    key = day_key(WEIGHT, date(2026, 10, 18))
    assert await _rows(sessionmaker, alice.id) == [
        (datetime(2026, 10, 18, 9, 0, tzinfo=UTC), "weight", Decimal("78.00"), "checkin", None, key)
    ]
    assert await _rows(sessionmaker, bob.id) == [
        (datetime(2026, 10, 18, 19, 0, tzinfo=UTC), "weight", Decimal("91.00"), "manual", None, key)
    ]
    assert listed_a == {"items": [{"date": "2026-10-18", "weight_kg": 78.0}]}
    assert listed_b == {"items": [{"date": "2026-10-18", "weight_kg": 91.0}]}


async def test_body_metrics_upsert_by_date(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    """Moved from the training repository's tests with its assertions (P9.1)."""
    manual = MeasurementSource.MANUAL
    async with sessionmaker.begin() as session:
        repo = BodyMeasurementRepository(session, OWNER_ID)
        await repo.put_day_entry(WEIGHT, date(2026, 10, 12), Decimal("78.4"), manual, UTC_ZONE)
        await repo.put_day_entry(WEIGHT, date(2026, 10, 14), Decimal("78.0"), manual, UTC_ZONE)
        stored = await repo.put_day_entry(
            WEIGHT, date(2026, 10, 12), Decimal("78.2"), manual, UTC_ZONE
        )
        assert stored.value == Decimal("78.20")
    async with sessionmaker() as session:
        repo = BodyMeasurementRepository(session, OWNER_ID)
        assert [(v.day.day, v.value) for v in await repo.daily(WEIGHT, UTC_ZONE)] == [
            (12, Decimal("78.20")),
            (14, Decimal("78.00")),
        ]
        latest = await repo.latest_daily(WEIGHT, UTC_ZONE, on_or_before=date(2026, 10, 13))
        assert latest is not None
        assert latest.day == date(2026, 10, 12)


def _sample(
    user_id: int, at: str, kg: str, name: str = "Scale", kind: str = "weight"
) -> BodyMeasurement:
    measured_at = datetime.fromisoformat(at)
    value = Decimal(kg)
    return BodyMeasurement(
        user_id=user_id,
        measured_at=measured_at,
        kind=kind,
        value=value,
        unit="kg" if kind == "weight" else "%",
        source=MeasurementSource.APPLE_HEALTH.value,
        source_name=name,
        dedup_key=sample_key(MeasurementKind(kind), measured_at, value, name),
    )


async def test_a_day_is_its_latest_sample_in_the_user_s_zone(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com", timezone="Europe/Istanbul")
    bob = await create_user(sessionmaker, "bob@example.com", timezone="America/Los_Angeles")
    async with sessionmaker.begin() as session:
        await BodyMeasurementRepository(session, alice.id).put_day_entry(
            WEIGHT, date(2026, 10, 17), Decimal("80.10"), MeasurementSource.MANUAL, ISTANBUL
        )
        session.add_all(
            [
                _sample(alice.id, "2026-10-18T07:00:00+03:00", "80.00"),
                _sample(alice.id, "2026-10-18T21:30:00+03:00", "79.40"),  # the day's latest
                _sample(alice.id, "2026-10-19T00:30:00+03:00", "79.10"),  # 10-18 in UTC
                _sample(alice.id, "2026-10-18T22:00:00+03:00", "18.50", kind="body_fat_pct"),
                _sample(bob.id, "2026-10-18T08:00:00-07:00", "79.70"),
                _sample(bob.id, "2026-10-18T23:30:00-07:00", "79.50"),  # 10-19 in UTC
                _sample(alice.id, "2026-10-20T08:00:00+03:00", "81.00", name="Scale A"),
            ]
        )
        await session.flush()
        # The same instant from another device: the later row wins the tie.
        session.add(_sample(alice.id, "2026-10-20T08:00:00+03:00", "81.20", name="Scale B"))

    async with sessionmaker() as session:
        mine = BodyMeasurementRepository(session, alice.id)
        theirs = BodyMeasurementRepository(session, bob.id)
        assert await mine.daily(WEIGHT, ISTANBUL) == [
            DailyValue(date(2026, 10, 17), Decimal("80.10")),
            DailyValue(date(2026, 10, 18), Decimal("79.40")),
            DailyValue(date(2026, 10, 19), Decimal("79.10")),
            DailyValue(date(2026, 10, 20), Decimal("81.20")),
        ]
        assert await mine.daily(WEIGHT, ISTANBUL, date(2026, 10, 18), date(2026, 10, 18)) == [
            DailyValue(date(2026, 10, 18), Decimal("79.40"))
        ]
        assert await mine.daily(MeasurementKind.BODY_FAT_PCT, ISTANBUL) == [
            DailyValue(date(2026, 10, 18), Decimal("18.50"))
        ]
        assert await mine.latest_daily(WEIGHT, ISTANBUL, on_or_before=date(2026, 10, 18)) == (
            DailyValue(date(2026, 10, 18), Decimal("79.40"))
        )
        assert await mine.latest_daily(WEIGHT, ISTANBUL, on_or_before=date(2026, 10, 16)) is None
        assert await theirs.daily(WEIGHT, LOS_ANGELES) == [
            DailyValue(date(2026, 10, 18), Decimal("79.50"))
        ]
        assert await theirs.latest_daily(WEIGHT, LOS_ANGELES) == DailyValue(
            date(2026, 10, 18), Decimal("79.50")
        )


async def test_the_bmr_and_the_list_read_the_day_the_user_wrote_in_any_zone(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    """12:00 in UTC+13 is 23:00 UTC the day before: the weight stays on the day it was written."""
    tonga = await create_user(sessionmaker, "tonga@example.com", timezone="Pacific/Tongatapu")
    profile = {
        "sex": "male",
        "birth_year": 1990,
        "height_cm": 180,
        "activity_baseline": "light",
        "kcal_target": 2600,
        "protein_target_g": 150,
    }
    async with signed_in(app, tonga) as api:
        assert (await api.put("/v1/nutrition/profile", json=profile)).status_code == 200
        put = await api.put("/v1/training/body-metrics/2026-10-10", json={"weight_kg": 80.0})
        assert put.status_code == 200
        got = (await api.get("/v1/nutrition/profile")).json()
        listed = (await api.get("/v1/training/body-metrics", params={"to": "2026-10-10"})).json()
    assert (got["weight_kg"], got["weight_date"]) == (80.0, "2026-10-10")
    assert listed == {"items": [{"date": "2026-10-10", "weight_kg": 80.0}]}
