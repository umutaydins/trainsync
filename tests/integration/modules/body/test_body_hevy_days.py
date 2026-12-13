"""P9.16, ADR 0040 and 0042: a user's Hevy rows, one per kind and local date at noon in the
user's zone, keyed by `sha256(hevy|kind|date)`.

`replace_hevy_days` inserts a new value, updates a changed one and leaves an equal one alone (no
write, no new data version); then it removes the user's Hevy rows that the values lack, within
the scope it is given: every row, the rows from a date on, or none. `delete_source` removes one
source of one user. Two users throughout (ADR 0035). Invented users and values only.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, create_user
from trainsync.modules.body.keys import hevy_day_key
from trainsync.modules.body.models import BodyMeasurement, MeasurementKind, MeasurementSource
from trainsync.modules.body.repository import (
    BodyMeasurementRepository,
    DayValue,
    HevyDaysWritten,
    HevyRemoval,
)
from trainsync.modules.stats.cache import data_version

ISTANBUL = ZoneInfo("Europe/Istanbul")
LOS_ANGELES = ZoneInfo("America/Los_Angeles")
WEIGHT = MeasurementKind.WEIGHT
BODY_FAT = MeasurementKind.BODY_FAT_PCT
LEAN_MASS = MeasurementKind.LEAN_MASS_KG
D1, D2, D3 = date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)

Row = tuple[int, datetime, str, Decimal, str, str | None, str, datetime]


@dataclass(frozen=True)
class People:
    alice: Account  # Europe/Istanbul, UTC+3
    bob: Account  # America/Los_Angeles, UTC-8 in December


@pytest.fixture
async def people(sessionmaker: async_sessionmaker[AsyncSession]) -> People:
    alice = await create_user(sessionmaker, "alice@example.com", timezone="Europe/Istanbul")
    bob = await create_user(sessionmaker, "bob@example.com", timezone="America/Los_Angeles")
    return People(alice, bob)


def _days(weight: str, days: tuple[date, ...] = (D1, D2, D3)) -> list[DayValue]:
    """A weight, a body fat and a lean mass on each day, each a step higher than the day before."""
    values: list[DayValue] = []
    for step, day in enumerate(days):
        values += [
            DayValue(WEIGHT, day, Decimal(weight) + step),
            DayValue(BODY_FAT, day, Decimal("20.5") + step),
            DayValue(LEAN_MASS, day, Decimal("60.25") + step),
        ]
    return values


async def _replace(
    sessionmaker: async_sessionmaker[AsyncSession],
    user: Account,
    values: list[DayValue],
    zone: ZoneInfo,
    remove: HevyRemoval = "none",
) -> HevyDaysWritten:
    async with sessionmaker.begin() as session:
        repo = BodyMeasurementRepository(session, user.id)
        return await repo.replace_hevy_days(values, zone, remove)


async def _rows(sessionmaker: async_sessionmaker[AsyncSession], user: Account) -> list[Row]:
    m = BodyMeasurement
    async with sessionmaker() as session:
        rows = await session.execute(
            select(
                m.id,
                m.measured_at,
                m.kind,
                m.value,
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


async def _day_entry(
    sessionmaker: async_sessionmaker[AsyncSession],
    user: Account,
    day: date,
    kg: str,
    source: MeasurementSource,
    zone: ZoneInfo,
) -> None:
    async with sessionmaker.begin() as session:
        repo = BodyMeasurementRepository(session, user.id)
        await repo.put_day_entry(WEIGHT, day, Decimal(kg), source, zone)


def _hevy(rows: list[Row]) -> list[tuple[str, date, Decimal]]:
    """The Hevy rows as (kind, local date in Istanbul, value)."""
    return [
        (kind, at.astimezone(ISTANBUL).date(), value)
        for _, at, kind, value, source, _, _, _ in rows
        if source == "hevy"
    ]


async def test_the_same_values_again_write_nothing(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    first = await _replace(sessionmaker, people.alice, _days("80"), ISTANBUL, "all")
    await _replace(sessionmaker, people.bob, _days("90"), LOS_ANGELES, "all")
    assert first == HevyDaysWritten(inserted=9, updated=0, unchanged=0, deleted=0)
    rows_a, rows_b = await _rows(sessionmaker, people.alice), await _rows(sessionmaker, people.bob)
    # Noon in Istanbul is 09:00 UTC; the source and its name; the key per kind and date.
    assert [
        (at, kind, value, source, name, key) for _, at, kind, value, source, name, key, _ in rows_a
    ] == [
        (
            datetime(v.day.year, v.day.month, v.day.day, 9, 0, tzinfo=UTC),
            v.kind.value,
            v.value,
            "hevy",
            "Hevy",
            hevy_day_key(v.kind, v.day),
        )
        for v in _days("80")
    ]
    versions = await _version(sessionmaker, people.alice), await _version(sessionmaker, people.bob)

    again = await _replace(sessionmaker, people.alice, _days("80"), ISTANBUL, "all")

    assert again == HevyDaysWritten(inserted=0, updated=0, unchanged=9, deleted=0)
    assert await _rows(sessionmaker, people.alice) == rows_a
    assert await _rows(sessionmaker, people.bob) == rows_b
    assert (
        await _version(sessionmaker, people.alice),
        await _version(sessionmaker, people.bob),
    ) == versions


async def test_a_changed_value_updates_its_row(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    await _replace(sessionmaker, people.alice, _days("80"), ISTANBUL)
    await _replace(sessionmaker, people.bob, _days("80"), LOS_ANGELES)
    before_a, before_b = (
        await _rows(sessionmaker, people.alice),
        await _rows(sessionmaker, people.bob),
    )
    changed = _days("80")
    changed[3] = DayValue(WEIGHT, D2, Decimal("79.95"))  # 81 on D2 before

    written = await _replace(sessionmaker, people.alice, changed, ISTANBUL, "all")

    assert written == HevyDaysWritten(inserted=0, updated=1, unchanged=8, deleted=0)
    after_a = await _rows(sessionmaker, people.alice)
    row_id, at, kind, _, source, name, key, created = before_a[3]
    assert (kind, at.astimezone(ISTANBUL).date()) == ("weight", D2)
    assert after_a == [
        *before_a[:3],
        (row_id, at, kind, Decimal("79.95"), source, name, key, created),
        *before_a[4:],
    ]
    assert await _rows(sessionmaker, people.bob) == before_b


async def test_what_the_values_leave_out_goes_from_the_given_day_on(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    alice, bob = people.alice, people.bob
    weights_and_fats = [v for v in _days("80") if v.kind != LEAN_MASS]
    await _replace(sessionmaker, alice, weights_and_fats, ISTANBUL)
    await _replace(sessionmaker, bob, weights_and_fats, LOS_ANGELES)
    await _day_entry(sessionmaker, alice, D2, "79.00", MeasurementSource.MANUAL, ISTANBUL)
    await _day_entry(sessionmaker, alice, D3, "79.50", MeasurementSource.CHECKIN, ISTANBUL)
    bob_before = await _rows(sessionmaker, bob)
    # Hevy now holds D2's weight and D3's weight and body fat; D2's body fat is gone.
    kept = [v for v in weights_and_fats if v.day != D1 and (v.day, v.kind) != (D2, BODY_FAT)]

    written = await _replace(sessionmaker, alice, kept, ISTANBUL, D2)

    assert written == HevyDaysWritten(inserted=0, updated=0, unchanged=3, deleted=1)
    rows = await _rows(sessionmaker, alice)
    # D1 lies before the scope: its rows stay although the values lack them.
    assert _hevy(rows) == [
        ("weight", D1, Decimal("80.00")),
        ("body_fat_pct", D1, Decimal("20.50")),
        ("weight", D2, Decimal("81.00")),
        ("weight", D3, Decimal("82.00")),
        ("body_fat_pct", D3, Decimal("22.50")),
    ]
    assert [(source, value) for _, _, _, value, source, _, _, _ in rows if source != "hevy"] == [
        ("manual", Decimal("79.00")),
        ("checkin", Decimal("79.50")),
    ]
    assert await _rows(sessionmaker, bob) == bob_before


async def test_with_every_row_in_scope_every_hevy_row_left_out_goes(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    alice, bob = people.alice, people.bob
    weights = [v for v in _days("80") if v.kind == WEIGHT]
    await _replace(sessionmaker, alice, weights, ISTANBUL)
    await _replace(sessionmaker, bob, weights, LOS_ANGELES)
    await _day_entry(sessionmaker, alice, D1, "79.00", MeasurementSource.MANUAL, ISTANBUL)
    bob_before = await _rows(sessionmaker, bob)

    one_left = await _replace(sessionmaker, alice, [weights[1]], ISTANBUL, "all")

    assert one_left == HevyDaysWritten(inserted=0, updated=0, unchanged=1, deleted=2)
    rows = await _rows(sessionmaker, alice)
    assert _hevy(rows) == [("weight", D2, Decimal("81.00"))]

    none_left = await _replace(sessionmaker, alice, [], ISTANBUL, "all")

    assert none_left == HevyDaysWritten(inserted=0, updated=0, unchanged=0, deleted=1)
    rows = await _rows(sessionmaker, alice)
    assert [(source, value) for _, _, _, value, source, _, _, _ in rows] == [
        ("manual", Decimal("79.00"))
    ]
    assert await _rows(sessionmaker, bob) == bob_before


async def test_with_none_in_scope_no_row_goes(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    alice = people.alice
    weights = [v for v in _days("80") if v.kind == WEIGHT]
    await _replace(sessionmaker, alice, weights, ISTANBUL)
    await _replace(sessionmaker, people.bob, weights, LOS_ANGELES)
    before = await _rows(sessionmaker, alice)

    written = await _replace(sessionmaker, alice, [weights[1]], ISTANBUL, "none")

    assert written == HevyDaysWritten(inserted=0, updated=0, unchanged=1, deleted=0)
    assert await _rows(sessionmaker, alice) == before


async def test_two_users_with_the_same_hevy_day_have_a_row_each(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    alice_s = await _replace(
        sessionmaker, people.alice, [DayValue(WEIGHT, D1, Decimal("80.1"))], ISTANBUL, "all"
    )
    bob_s = await _replace(
        sessionmaker, people.bob, [DayValue(WEIGHT, D1, Decimal("90.1"))], LOS_ANGELES, "all"
    )

    assert alice_s == bob_s == HevyDaysWritten(inserted=1, updated=0, unchanged=0, deleted=0)
    key = hevy_day_key(WEIGHT, D1)
    alice_rows = await _rows(sessionmaker, people.alice)
    bob_rows = await _rows(sessionmaker, people.bob)
    # 12:00 in Istanbul (UTC+3) and in Los Angeles (UTC-8): the same key, a row each.
    assert [(r[1], r[3], r[6]) for r in alice_rows] == [
        (datetime(2026, 12, 1, 9, 0, tzinfo=UTC), Decimal("80.10"), key)
    ]
    assert [(r[1], r[3], r[6]) for r in bob_rows] == [
        (datetime(2026, 12, 1, 20, 0, tzinfo=UTC), Decimal("90.10"), key)
    ]


async def test_rows_written_again_after_a_zone_change_move_to_the_new_noon(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    """Istanbul (UTC+3) to Los Angeles (UTC-8), 11 hours: a row read again moves to the new
    zone's noon; a row not read again keeps its noon, whose date holds in the new zone."""
    weights = [v for v in _days("80") if v.kind == WEIGHT]
    await _replace(sessionmaker, people.alice, weights, ISTANBUL)
    await _replace(sessionmaker, people.bob, weights, LOS_ANGELES)
    before = await _rows(sessionmaker, people.alice)
    bob_before = await _rows(sessionmaker, people.bob)

    written = await _replace(sessionmaker, people.alice, weights[:2], LOS_ANGELES)

    assert written == HevyDaysWritten(inserted=0, updated=2, unchanged=0, deleted=0)
    after = await _rows(sessionmaker, people.alice)
    assert [(row_id, at) for row_id, at, *_ in after] == [
        (before[0][0], datetime(2026, 12, 1, 20, 0, tzinfo=UTC)),
        (before[1][0], datetime(2026, 12, 2, 20, 0, tzinfo=UTC)),
        (before[2][0], datetime(2026, 12, 3, 9, 0, tzinfo=UTC)),
    ]
    assert after[2][1].astimezone(LOS_ANGELES).date() == D3  # 01:00 on D3 in Los Angeles
    assert await _rows(sessionmaker, people.bob) == bob_before


async def test_delete_source_removes_only_that_source_of_that_user(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    alice, bob = people.alice, people.bob
    for user, zone in ((alice, ISTANBUL), (bob, LOS_ANGELES)):
        await _replace(sessionmaker, user, _days("80"), zone)
        await _day_entry(sessionmaker, user, D1, "79.00", MeasurementSource.MANUAL, zone)
        await _day_entry(sessionmaker, user, D2, "79.50", MeasurementSource.CHECKIN, zone)
        async with sessionmaker.begin() as session:
            await BodyMeasurementRepository(session, user.id).put_sample(
                WEIGHT,
                datetime(2026, 12, 3, 7, 0, tzinfo=zone),
                Decimal("79.8"),
                MeasurementSource.APPLE_HEALTH,
                "Apple Health",
            )
    alice_before, bob_before = await _rows(sessionmaker, alice), await _rows(sessionmaker, bob)

    async with sessionmaker.begin() as session:
        deleted = await BodyMeasurementRepository(session, alice.id).delete_source(
            MeasurementSource.HEVY
        )

    assert deleted == 9
    assert await _rows(sessionmaker, alice) == [r for r in alice_before if r[4] != "hevy"]
    assert [r[4] for r in await _rows(sessionmaker, alice)] == ["manual", "checkin", "apple_health"]
    assert await _rows(sessionmaker, bob) == bob_before


async def test_five_years_of_three_kinds_are_written_in_chunks(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    """1,826 days x 3 kinds: 5,478 rows of 8 columns, more parameters than asyncpg takes in one
    statement (32,767)."""
    first = date(2021, 12, 2)
    days = tuple(first + timedelta(days=n) for n in range(1826))
    values: list[DayValue] = []
    for day in days:
        values += [
            DayValue(WEIGHT, day, Decimal("70.25")),
            DayValue(BODY_FAT, day, Decimal("20.5")),
            DayValue(LEAN_MASS, day, Decimal("55.75")),
        ]
    await _replace(sessionmaker, people.bob, [DayValue(WEIGHT, D1, Decimal("90"))], LOS_ANGELES)

    written = await _replace(sessionmaker, people.alice, values, ISTANBUL, "all")

    assert written == HevyDaysWritten(inserted=5478, updated=0, unchanged=0, deleted=0)
    async with sessionmaker() as session:
        rows = await session.execute(
            select(BodyMeasurement.user_id, func.count()).group_by(BodyMeasurement.user_id)
        )
        counts = {user_id: count for user_id, count in rows.all()}
    assert counts == {people.alice.id: 5478, people.bob.id: 1}
