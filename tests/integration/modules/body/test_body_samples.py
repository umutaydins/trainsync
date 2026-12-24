"""P9.2, ADR 0042 and 0049: many samples of a device at once, each unique per user by its sample
key. A sample the user has is not written again, whatever window of days it comes in.

Two users throughout (ADR 0035), with the same samples. Invented users and values only.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, create_user
from trainsync.modules.body.keys import sample_key
from trainsync.modules.body.models import BodyMeasurement, MeasurementKind, MeasurementSource
from trainsync.modules.body.repository import BodyMeasurementRepository, SampleValue
from trainsync.modules.stats.cache import data_version

WEIGHT = MeasurementKind.WEIGHT
ISTANBUL = timezone(timedelta(hours=3))
AT = datetime(2026, 10, 18, 7, 42, 10, tzinfo=ISTANBUL)
IN_UTC = datetime(2026, 10, 18, 4, 42, 10, tzinfo=UTC)
NAME = "Xiaomi Home"
MORNING = [
    SampleValue(WEIGHT, AT, Decimal("78.40"), NAME),
    SampleValue(MeasurementKind.BODY_FAT_PCT, AT, Decimal("22.10"), NAME),
    SampleValue(MeasurementKind.LEAN_MASS_KG, AT, Decimal("61.20"), NAME),
    SampleValue(MeasurementKind.HEIGHT_CM, AT, Decimal("178.00"), None),
    SampleValue(MeasurementKind.RESTING_HR, AT, Decimal("52.00"), "Saat"),
]

Row = tuple[int, datetime, str, Decimal, str, str, str | None, str, datetime]


@dataclass(frozen=True)
class People:
    alice: Account
    bob: Account


@pytest.fixture
async def people(sessionmaker: async_sessionmaker[AsyncSession]) -> People:
    alice = await create_user(sessionmaker, "alice@example.com", timezone="Europe/Istanbul")
    bob = await create_user(sessionmaker, "bob@example.com", timezone="America/Los_Angeles")
    return People(alice, bob)


async def _put(
    sessionmaker: async_sessionmaker[AsyncSession], user: Account, samples: list[SampleValue]
) -> int:
    async with sessionmaker.begin() as session:
        repo = BodyMeasurementRepository(session, user.id)
        return await repo.put_samples(samples, MeasurementSource.APPLE_HEALTH)


async def _rows(sessionmaker: async_sessionmaker[AsyncSession], user: Account) -> list[Row]:
    m = BodyMeasurement
    async with sessionmaker() as session:
        rows = await session.execute(
            select(
                m.id,
                m.measured_at,
                m.kind,
                m.value,
                m.unit,
                m.source,
                m.source_name,
                m.dedup_key,
                m.created_at,
            )
            .where(m.user_id == user.id)
            .order_by(m.id)
        )
        return [tuple(r) for r in rows.all()]  # type: ignore[misc]


async def _version(sessionmaker: async_sessionmaker[AsyncSession], user: Account) -> int:
    async with sessionmaker() as session:
        return await data_version(session, user.id)


async def test_the_same_samples_again_insert_nothing(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    assert await _put(sessionmaker, people.alice, MORNING) == 5
    rows_a = await _rows(sessionmaker, people.alice)
    assert await _rows(sessionmaker, people.bob) == []
    assert await _put(sessionmaker, people.bob, MORNING) == 5  # Alice's are not Bob's
    rows_b = await _rows(sessionmaker, people.bob)
    units = ["kg", "%", "kg", "cm", "bpm"]
    for rows in (rows_a, rows_b):
        assert [row[1:8] for row in rows] == [
            (IN_UTC, s.kind.value, s.value, unit, "apple_health", s.source_name, key)
            for s, unit in zip(MORNING, units, strict=True)
            for key in [sample_key(s.kind, s.measured_at, s.value, s.source_name)]
        ]
    versions = [await _version(sessionmaker, user) for user in (people.alice, people.bob)]

    assert await _put(sessionmaker, people.alice, list(reversed(MORNING))) == 0
    assert await _put(sessionmaker, people.bob, MORNING) == 0

    assert await _rows(sessionmaker, people.alice) == rows_a
    assert await _rows(sessionmaker, people.bob) == rows_b
    # Nothing was written, so no cached statistic grows old (ADR 0038).
    assert [await _version(sessionmaker, user) for user in (people.alice, people.bob)] == versions


async def test_a_window_of_three_days_that_moves_by_one_brings_one_day(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    days = [
        SampleValue(WEIGHT, AT + timedelta(days=n), Decimal("78.40") - n, NAME) for n in range(4)
    ]
    assert await _put(sessionmaker, people.bob, days[:1]) == 1
    assert await _put(sessionmaker, people.alice, days[:3]) == 3
    assert await _put(sessionmaker, people.alice, days[1:]) == 1
    assert [(row[1], row[3]) for row in await _rows(sessionmaker, people.alice)] == [
        (IN_UTC + timedelta(days=n), Decimal("78.40") - n) for n in range(4)
    ]
    assert len(await _rows(sessionmaker, people.bob)) == 1


async def test_a_sample_that_stands_twice_is_one_row(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    """Also as it comes before rounding: the same second and the same hundredth."""
    again = SampleValue(
        WEIGHT, IN_UTC + timedelta(milliseconds=400), Decimal("78.40000152587891"), NAME
    )
    assert await _put(sessionmaker, people.alice, [MORNING[0], again, MORNING[0]]) == 1
    assert len(await _rows(sessionmaker, people.alice)) == 1
    assert await _put(sessionmaker, people.alice, []) == 0


async def test_another_second_value_name_or_kind_is_another_sample(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    samples = [
        SampleValue(WEIGHT, AT, Decimal("78.40"), NAME),
        SampleValue(WEIGHT, AT + timedelta(seconds=1), Decimal("78.40"), NAME),
        SampleValue(WEIGHT, AT, Decimal("78.41"), NAME),
        SampleValue(WEIGHT, AT, Decimal("78.40"), "Scale"),
        SampleValue(WEIGHT, AT, Decimal("78.40"), None),
        SampleValue(MeasurementKind.LEAN_MASS_KG, AT, Decimal("78.40"), NAME),
    ]
    assert await _put(sessionmaker, people.alice, samples) == 6
    assert len(await _rows(sessionmaker, people.alice)) == 6


async def test_five_thousand_samples_are_written_in_several_statements(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    """The largest request there is: 8 parameters a row, more than asyncpg takes in one statement
    (32,767). The last sample is the first one again, in another statement."""
    samples = [
        SampleValue(WEIGHT, AT - timedelta(minutes=n), Decimal("78.40"), NAME) for n in range(4999)
    ]
    assert await _put(sessionmaker, people.bob, MORNING) == 5

    assert await _put(sessionmaker, people.alice, [*samples, samples[0]]) == 4999

    async with sessionmaker() as session:
        rows = await session.execute(
            select(BodyMeasurement.user_id, func.count()).group_by(BodyMeasurement.user_id)
        )
        counts = {user_id: count for user_id, count in rows.all()}
    assert counts == {people.alice.id: 4999, people.bob.id: 5}
