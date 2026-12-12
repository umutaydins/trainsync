"""Migration 0024 (P9.1, ADR 0042): every `body_metrics` row moves into `body_measurements` as a
day entry at 12:00 local time, the checks and keys of both new tables hold, and the downgrade
keeps each local day's latest weight.

Seeded at 0023 with three users in three zones (UTC+3, UTC-7/-8, UTC+13), the US daylight saving
days, and one date all three share. Invented users and weights only.
"""

import asyncio
import hashlib
import re
from collections.abc import Iterator
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from tests.support.containers import alembic_config
from trainsync.modules.body.models import MeasurementKind
from trainsync.modules.body.repository import BodyMeasurementRepository

ZONES = {"alice": "Europe/Istanbul", "bob": "America/Los_Angeles", "carol": "Pacific/Tongatapu"}
# body_metrics at 0023: (user, date, kg). 2026-03-08 and 2026-11-01 are the US daylight saving
# days; 2026-10-18 is a date all three share, with the same weight for Alice and Bob.
OLD_ROWS = [
    ("alice", "2026-03-29", "81.00"),
    ("alice", "2026-10-17", "80.10"),
    ("alice", "2026-10-18", "79.90"),
    ("bob", "2026-03-08", "71.00"),
    ("bob", "2026-10-18", "79.90"),
    ("bob", "2026-11-01", "70.25"),
    ("carol", "2026-10-18", "60.00"),
]
# 12:00 local of each date in UTC, worked out by hand: +03; -07 in summer, -08 in winter; +13.
NOON_UTC = {
    ("alice", "2026-03-29"): "2026-03-29 09:00",
    ("alice", "2026-10-17"): "2026-10-17 09:00",
    ("alice", "2026-10-18"): "2026-10-18 09:00",
    ("bob", "2026-03-08"): "2026-03-08 19:00",  # 12:00 PDT, the clocks went forward at 02:00
    ("bob", "2026-10-18"): "2026-10-18 19:00",
    ("bob", "2026-11-01"): "2026-11-01 20:00",  # 12:00 PST, the clocks went back at 02:00
    ("carol", "2026-10-18"): "2026-10-17 23:00",  # the UTC date is the day before
}


def _day_key(day: str) -> str:
    return hashlib.sha256(f"day|weight|{day}".encode()).hexdigest()


async def _run(url: str, sql: str, **params: object) -> list[tuple[Any, ...]]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params)
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def run(url: str, sql: str, **params: object) -> list[tuple[Any, ...]]:
    return asyncio.run(_run(url, sql, **params))


def _exists(url: str, table: str) -> bool:
    return bool(run(url, "SELECT to_regclass(:t) IS NOT NULL", t=table)[0][0])


def _versions(url: str) -> dict[str, int]:
    rows = run(
        url,
        "SELECT u.display_name, v.version FROM user_data_versions v"
        " JOIN users u ON u.id = v.user_id",
    )
    return {name: int(version) for name, version in rows if name in ZONES}


def _old_rows(url: str) -> list[tuple[str, str, str]]:
    rows = run(
        url,
        "SELECT u.display_name, m.date, m.weight_kg FROM body_metrics m"
        " JOIN users u ON u.id = m.user_id ORDER BY u.display_name, m.date",
    )
    return [(name, day.isoformat(), str(kg)) for name, day, kg in rows]


def _add_user(url: str, name: str, zone: str) -> None:
    run(
        url,
        "INSERT INTO users (email, password_hash, display_name, role, timezone)"
        " VALUES (:e, '!', :n, 'user', :z)",
        e=f"{name}@example.com",
        n=name,
        z=zone,
    )


def _add_old_row(url: str, name: str, day: str, kg: str) -> None:
    run(
        url,
        "INSERT INTO body_metrics (user_id, date, weight_kg)"
        " SELECT id, :d, :kg FROM users WHERE display_name = :n",
        d=date.fromisoformat(day),
        kg=Decimal(kg),
        n=name,
    )


@pytest.fixture
def at_0023(pg_url: str) -> Iterator[Config]:
    """Three users with the old rows at 0023; back at head afterwards."""
    config = alembic_config(pg_url)
    command.downgrade(config, "0023")
    try:
        for name, zone in ZONES.items():
            _add_user(pg_url, name, zone)
        for name, day, kg in OLD_ROWS:
            _add_old_row(pg_url, name, day, kg)
        yield config
    finally:
        command.upgrade(config, "head")


async def _daily(url: str, name: str) -> dict[str, str]:
    """A user's daily weights as the application reads them, in the user's zone."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with async_sessionmaker(engine)() as session:
            (user_id,) = (
                await session.execute(
                    text("SELECT id FROM users WHERE display_name = :n"), {"n": name}
                )
            ).one()
            repo = BodyMeasurementRepository(session, user_id)
            days = await repo.daily(MeasurementKind.WEIGHT, ZoneInfo(ZONES[name]))
            return {v.day.isoformat(): str(v.value) for v in days}
    finally:
        await engine.dispose()


def test_0024_moves_every_weight_of_every_user(pg_url: str, at_0023: Config) -> None:
    before = _versions(pg_url)
    command.upgrade(at_0023, "0024")

    assert not _exists(pg_url, "body_metrics")
    rows = run(
        pg_url,
        "SELECT u.display_name, to_char(m.measured_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI'),"
        " to_char(m.measured_at AT TIME ZONE u.timezone, 'YYYY-MM-DD HH24:MI'), m.kind, m.value,"
        " m.unit, m.source, m.source_name, m.dedup_key"
        " FROM body_measurements m JOIN users u ON u.id = m.user_id ORDER BY m.id",
    )
    expected = [
        (
            name,
            NOON_UTC[(name, day)],
            f"{day} 12:00",
            "weight",
            Decimal(kg),
            "kg",
            "manual",
            None,
            _day_key(day),
        )
        for name, day, kg in OLD_ROWS
    ]
    assert sorted(rows) == sorted(expected)
    for name in ZONES:
        assert asyncio.run(_daily(pg_url, name)) == {d: kg for n, d, kg in OLD_ROWS if n == name}
    # The trigger of ADR 0038 bumped each user's data version once per moved row.
    moved = {name: sum(1 for n, _, _ in OLD_ROWS if n == name) for name in ZONES}
    assert _versions(pg_url) == {name: before[name] + moved[name] for name in ZONES}


def test_0024_stops_on_an_unknown_zone_before_any_row_moves(pg_url: str, at_0023: Config) -> None:
    """A15: a user with rows in a zone PostgreSQL does not know stops the whole upgrade."""
    _add_user(pg_url, "dave", "Mars/Olympus_Mons")
    _add_old_row(pg_url, "dave", "2026-10-18", "90.00")
    rows = _old_rows(pg_url)
    versions = _versions(pg_url)
    try:
        with pytest.raises(DBAPIError, match="time zone"):
            command.upgrade(at_0023, "0024")
        assert run(pg_url, "SELECT version_num FROM alembic_version") == [("0023",)]
        assert not _exists(pg_url, "body_measurements")
        assert not _exists(pg_url, "goals")
        assert _old_rows(pg_url) == rows
        assert _versions(pg_url) == versions
    finally:
        run(
            pg_url,
            "DELETE FROM body_metrics"
            " WHERE user_id = (SELECT id FROM users WHERE display_name = 'dave')",
        )
    # Without rows to move, the same zone stops nothing.
    command.upgrade(at_0023, "0024")
    assert len(run(pg_url, "SELECT id FROM body_measurements")) == len(OLD_ROWS)


def test_0024_downgrade_keeps_each_local_day_s_latest_weight(pg_url: str, at_0023: Config) -> None:
    command.upgrade(at_0023, "0024")
    for name, at, kind, value, unit, key in (
        ("alice", "2026-10-18 21:30+03", "weight", "79.40", "kg", "s1"),  # later on 10-18
        ("alice", "2026-10-19 00:30+03", "weight", "79.10", "kg", "s2"),  # 10-19 local, 10-18 UTC
        ("alice", "2026-10-18 22:00+03", "body_fat_pct", "18.50", "%", "s3"),  # another kind
        ("bob", "2026-10-18 23:30-07", "weight", "79.50", "kg", "s4"),  # 10-18 local, 10-19 UTC
        ("bob", "2026-10-18 08:00-07", "weight", "79.70", "kg", "s5"),  # earlier than the moved row
    ):
        run(
            pg_url,
            "INSERT INTO body_measurements (user_id, measured_at, kind, value, unit, source,"
            " source_name, dedup_key) SELECT id, :at, :kind, :value, :unit,"
            " 'apple_health', 'Scale', :key FROM users WHERE display_name = :n",
            at=datetime.fromisoformat(at),
            kind=kind,
            value=Decimal(value),
            unit=unit,
            key=key,
            n=name,
        )
    run(
        pg_url,
        "INSERT INTO goals (user_id, kind, target)"
        " SELECT id, 'weight', 78 FROM users WHERE display_name = 'alice'",
    )

    command.downgrade(at_0023, "0023")

    assert not _exists(pg_url, "body_measurements")
    assert not _exists(pg_url, "goals")
    latest = {
        ("alice", "2026-10-18"): "79.40",
        ("alice", "2026-10-19"): "79.10",
        ("bob", "2026-10-18"): "79.50",
    }
    old = {(n, d): kg for n, d, kg in OLD_ROWS}
    assert _old_rows(pg_url) == sorted((n, d, kg) for (n, d), kg in {**old, **latest}.items())

    command.upgrade(at_0023, "0024")  # the rows the downgrade kept move again, at noon
    again = run(
        pg_url,
        "SELECT u.display_name,"
        " to_char(m.measured_at AT TIME ZONE u.timezone, 'YYYY-MM-DD HH24:MI'), m.value,"
        " m.source, m.dedup_key FROM body_measurements m JOIN users u ON u.id = m.user_id",
    )
    assert sorted(again) == sorted(
        (n, f"{d} 12:00", Decimal(kg), "manual", _day_key(d))
        for (n, d), kg in {**old, **latest}.items()
    )


async def _attempt(conn: AsyncConnection, sql: str) -> str:
    """The name of the constraint that refused the insert, or "accepted"."""
    try:
        async with conn.begin_nested():
            await conn.execute(text(sql))
    except IntegrityError as exc:
        found = re.search(r'constraint "(\w+)"', str(exc.orig))
        return found.group(1) if found else str(exc.orig)
    return "accepted"


def _measurement(
    user: int, kind: str, value: str, unit: str, source: str = "manual", key: str = ""
) -> str:
    key = key or f"{kind}-{value}-{unit}-{source}"
    return (
        "INSERT INTO body_measurements (user_id, measured_at, kind, value, unit, source,"  # noqa: S608  (test constants)
        f" dedup_key) VALUES ({user}, '2026-10-18 07:00+03', '{kind}', {value}, '{unit}',"
        f" '{source}', '{key}')"
    )


def _goal(
    user: int, kind: str, target: str, exercise: int | None = None, active: bool = True
) -> str:
    return (
        "INSERT INTO goals (user_id, kind, target, exercise_id, active) VALUES"  # noqa: S608  (test constants)
        f" ({user}, '{kind}', {target}, {'NULL' if exercise is None else exercise}, {active})"
    )


async def test_the_checks_and_keys_hold(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        outer = await conn.begin()
        a, b = (
            await conn.execute(
                text(
                    "INSERT INTO users (email, password_hash, display_name, timezone) VALUES"
                    " ('a@example.com', '!', 'a', 'UTC'), ('b@example.com', '!', 'b', 'UTC')"
                    " RETURNING id"
                )
            )
        ).scalars()
        e1, e2 = (
            await conn.execute(
                text("SELECT id FROM exercises WHERE user_id IS NULL ORDER BY id LIMIT 2")
            )
        ).scalars()
        m, g = _measurement, _goal
        cases = [
            ("kind steps", m(a, "steps", "1", "kg"), "ck_body_measurements_kind"),
            ("weight in %", m(a, "weight", "80", "%"), "ck_body_measurements_unit"),
            ("body fat in kg", m(a, "body_fat_pct", "20", "kg"), "ck_body_measurements_unit"),
            ("weight 0", m(a, "weight", "0", "kg"), "ck_body_measurements_value"),
            ("weight 500", m(a, "weight", "500", "kg"), "ck_body_measurements_value"),
            ("body fat 100", m(a, "body_fat_pct", "100", "%"), "ck_body_measurements_value"),
            ("lean mass 500", m(a, "lean_mass_kg", "500", "kg"), "ck_body_measurements_value"),
            ("height 300", m(a, "height_cm", "300", "cm"), "ck_body_measurements_value"),
            ("bmi 200", m(a, "bmi", "200", "kg/m2"), "ck_body_measurements_value"),
            ("resting hr 300", m(a, "resting_hr", "300", "bpm"), "ck_body_measurements_value"),
            ("weight 499.99", m(a, "weight", "499.99", "kg"), "accepted"),
            ("body fat 99.99", m(a, "body_fat_pct", "99.99", "%"), "accepted"),
            ("lean mass 64", m(a, "lean_mass_kg", "64", "kg"), "accepted"),
            ("height 180", m(a, "height_cm", "180", "cm"), "accepted"),
            ("bmi 24.5", m(a, "bmi", "24.5", "kg/m2"), "accepted"),
            ("resting hr 52", m(a, "resting_hr", "52", "bpm"), "accepted"),
            ("source apple_health", m(a, "weight", "80.1", "kg", "apple_health"), "accepted"),
            (
                "source apple_health_export",
                m(a, "weight", "80.2", "kg", "apple_health_export"),
                "accepted",
            ),
            ("source checkin", m(a, "weight", "80.3", "kg", "checkin"), "accepted"),
            ("source hevy (P9.16)", m(a, "weight", "80.4", "kg", "hevy"), "accepted"),
            (
                "source garmin",
                m(a, "weight", "80.5", "kg", "garmin"),
                "ck_body_measurements_source",
            ),
            ("a's key k1", m(a, "weight", "70", "kg", key="k1"), "accepted"),
            (
                "a's key k1 again",
                m(a, "weight", "71", "kg", key="k1"),
                "uq_body_measurements_user_dedup_key",
            ),
            ("b's key k1", m(b, "weight", "70", "kg", key="k1"), "accepted"),
            ("goal kind steps", g(a, "steps", "1"), "ck_goals_kind"),
            ("e1rm without an exercise", g(a, "e1rm", "120"), "ck_goals_exercise"),
            ("weight with an exercise", g(a, "weight", "78", e1), "ck_goals_exercise"),
            ("weight target 0", g(a, "weight", "0"), "ck_goals_target"),
            ("weight target 500", g(a, "weight", "500"), "ck_goals_target"),
            ("body fat target 100", g(a, "body_fat_pct", "100"), "ck_goals_target"),
            ("e1rm target 1000", g(a, "e1rm", "1000", e1), "ck_goals_target"),
            ("weekly volume 1000000", g(a, "weekly_volume", "1000000"), "ck_goals_target"),
            ("running 1000 km", g(a, "running_km", "1000"), "ck_goals_target"),
            ("an unknown exercise", g(a, "e1rm", "120", 999_999), "fk_goals_exercise_id_exercises"),
            ("a's weight goal", g(a, "weight", "78"), "accepted"),
            ("a's second active weight goal", g(a, "weight", "77"), "uq_goals_active_kind"),
            ("a's second weight goal, inactive", g(a, "weight", "77", active=False), "accepted"),
            ("b's active weight goal", g(b, "weight", "70"), "accepted"),
            ("a's e1rm goal on one exercise", g(a, "e1rm", "120", e1), "accepted"),
            (
                "a's second active e1rm goal on it",
                g(a, "e1rm", "125", e1),
                "uq_goals_active_exercise",
            ),
            ("a's active e1rm goal on another", g(a, "e1rm", "100", e2), "accepted"),
            ("weekly volume 999999.99", g(a, "weekly_volume", "999999.99"), "accepted"),
            ("running 999.99 km", g(a, "running_km", "999.99"), "accepted"),
        ]
        found = {label: await _attempt(conn, sql) for label, sql, _ in cases}
        await outer.rollback()
    assert found == {label: expected for label, _, expected in cases}
