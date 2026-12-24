"""P9.2, ADR 0049: the totals of a day (`daily_totals`) and `GET /v1/body/daily-totals`.

One value per user, kind, day and source. The higher of two stays, in whatever order they come: a
lower one is a part of the day. Two users throughout (ADR 0035), in two zones and with totals of
the same kind, day and source. Invented users and values only.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import permutations
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, create_user, signed_in
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.body.models import DailyTotal, TotalKind, TotalSource
from trainsync.modules.body.totals import DailyTotalRepository, DayTotal, TotalsWritten

# 00:30 on 10-30 in Istanbul, 14:30 on 10-29 in Los Angeles.
NOW = datetime(2026, 10, 29, 21, 30, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
TOTALS = "/v1/body/daily-totals"
STEPS = TotalKind.STEPS
KCAL = TotalKind.ACTIVE_KCAL
PHONE = TotalSource.APPLE_HEALTH
EXPORT = TotalSource.APPLE_HEALTH_EXPORT
DAY = date(2026, 10, 18)
NEXT_DAY = date(2026, 10, 19)

Row = tuple[str, date, str, Decimal, datetime]


@dataclass(frozen=True)
class People:
    alice: Account
    bob: Account


@pytest.fixture
async def people(sessionmaker: async_sessionmaker[AsyncSession]) -> People:
    alice = await create_user(sessionmaker, "alice@example.com", timezone="Europe/Istanbul")
    bob = await create_user(sessionmaker, "bob@example.com", timezone="America/Los_Angeles")
    return People(alice, bob)


@pytest.fixture
async def app(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(integration_settings)
    app.state.clock = lambda: NOW
    async with LifespanManager(app):
        yield app


async def _put(
    sessionmaker: async_sessionmaker[AsyncSession],
    user: Account,
    totals: list[DayTotal],
    source: TotalSource = PHONE,
    now: datetime = NOW,
) -> TotalsWritten:
    async with sessionmaker.begin() as session:
        return await DailyTotalRepository(session, user.id).put(totals, source, now)


async def _rows(sessionmaker: async_sessionmaker[AsyncSession], user: Account) -> list[Row]:
    t = DailyTotal
    async with sessionmaker() as session:
        rows = await session.execute(
            select(t.kind, t.date, t.source, t.value, t.updated_at)
            .where(t.user_id == user.id)
            .order_by(t.kind, t.date, t.source)
        )
        return [tuple(r) for r in rows.all()]  # type: ignore[misc]


def _steps(value: str, day: date = DAY) -> DayTotal:
    return DayTotal(STEPS, day, Decimal(value))


async def _get(api: httpx.AsyncClient, **params: str) -> dict[str, Any]:
    response = await api.get(TOTALS, params=params)
    assert response.status_code == 200, response.text
    answer: dict[str, Any] = response.json()
    return answer


# ---------------------------------------------------------------- writing


@pytest.mark.parametrize("sent", list(permutations(("1200", "9800", "6000"))), ids="-".join)
async def test_the_highest_total_of_a_day_stays_in_whatever_order_they_come(
    sessionmaker: async_sessionmaker[AsyncSession], people: People, sent: tuple[str, ...]
) -> None:
    """And `updated_at` says when the value last changed. Bob's of the same day stays his."""
    await _put(sessionmaker, people.bob, [_steps("5000")])
    stored, changed_at = Decimal(0), NOW
    for hours, value in enumerate(sent):
        at = NOW + timedelta(hours=hours)
        grew = Decimal(value) > stored
        first = hours == 0
        written = await _put(sessionmaker, people.alice, [_steps(value)], now=at)
        assert written == TotalsWritten(inserted=int(first), updated=int(grew and not first))
        if grew:
            stored, changed_at = Decimal(value), at
        assert await _rows(sessionmaker, people.alice) == [
            ("steps", DAY, "apple_health", stored, changed_at)
        ]
    assert stored == 9800
    assert await _rows(sessionmaker, people.bob) == [
        ("steps", DAY, "apple_health", Decimal("5000.00"), NOW)
    ]


async def test_the_same_totals_again_change_nothing(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    totals = [_steps("8214"), _steps("9800", NEXT_DAY), DayTotal(KCAL, DAY, Decimal("412.34"))]
    for user in (people.alice, people.bob):
        assert await _put(sessionmaker, user, totals) == TotalsWritten(inserted=3, updated=0)
    before = await _rows(sessionmaker, people.alice)

    again = await _put(sessionmaker, people.alice, totals, now=LATER)
    none = await _put(sessionmaker, people.alice, [], now=LATER)

    assert again == none == TotalsWritten(inserted=0, updated=0)
    assert await _rows(sessionmaker, people.alice) == before
    assert await _rows(sessionmaker, people.bob) == before


async def test_a_window_that_moves_brings_the_new_day_and_what_has_grown(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    """The oldest day of the second window comes cut in half."""
    await _put(sessionmaker, people.alice, [_steps("9800"), _steps("1200", NEXT_DAY)])
    written = await _put(
        sessionmaker,
        people.alice,
        [_steps("4100"), _steps("7600", NEXT_DAY), _steps("300", date(2026, 10, 20))],
        now=LATER,
    )
    assert written == TotalsWritten(inserted=1, updated=1)
    assert [
        (day, value, at) for _, day, _, value, at in await _rows(sessionmaker, people.alice)
    ] == [
        (DAY, Decimal("9800.00"), NOW),
        (NEXT_DAY, Decimal("7600.00"), LATER),
        (date(2026, 10, 20), Decimal("300.00"), LATER),
    ]


async def test_each_kind_day_and_source_has_a_total_of_its_own(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    await _put(sessionmaker, people.alice, [_steps("8214"), _steps("9800", NEXT_DAY)])
    await _put(sessionmaker, people.alice, [DayTotal(KCAL, DAY, Decimal("412.34"))])
    exported = await _put(sessionmaker, people.alice, [_steps("100")], EXPORT, LATER)
    assert exported == TotalsWritten(inserted=1, updated=0)
    assert await _rows(sessionmaker, people.alice) == [
        ("active_kcal", DAY, "apple_health", Decimal("412.34"), NOW),
        ("steps", DAY, "apple_health", Decimal("8214.00"), NOW),
        ("steps", DAY, "apple_health_export", Decimal("100.00"), LATER),
        ("steps", NEXT_DAY, "apple_health", Decimal("9800.00"), NOW),
    ]


async def test_more_totals_than_one_statement_takes(
    sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    """6 parameters a row, and asyncpg takes at most 32,767 a statement."""
    many = [_steps("8214", DAY - timedelta(days=n)) for n in range(5500)]
    written = await _put(sessionmaker, people.alice, many)
    assert written == TotalsWritten(inserted=5500, updated=0)
    grown = await _put(sessionmaker, people.alice, [_steps("8215", t.day) for t in many])
    assert grown == TotalsWritten(inserted=0, updated=5500)


# ---------------------------------------------------------------- reading


async def test_the_days_asked_for_oldest_first(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    """Both ends inclusive, of one kind, of the caller alone. The day is the stored one in every
    zone: midnight of the 18th in Istanbul is still the 17th in Los Angeles."""
    days = [date(2026, 10, n) for n in (19, 16, 18, 15, 20)]
    for user, more in ((people.alice, 0), (people.bob, 7)):
        await _put(sessionmaker, user, [_steps(str(d.day * 100 + more), d) for d in days])
        await _put(sessionmaker, user, [DayTotal(KCAL, DAY, Decimal("412.34") + more)])
    window = {"from": "2026-10-16", "to": "2026-10-19"}
    async with signed_in(app, people.alice) as as_alice, signed_in(app, people.bob) as as_bob:
        assert await _get(as_alice, kind="steps", **window) == {
            "kind": "steps",
            **window,
            "days": [
                {"date": "2026-10-16", "value": 1600.0},
                {"date": "2026-10-18", "value": 1800.0},
                {"date": "2026-10-19", "value": 1900.0},
            ],
        }
        assert (await _get(as_bob, kind="steps", **window))["days"] == [
            {"date": "2026-10-16", "value": 1607.0},
            {"date": "2026-10-18", "value": 1807.0},
            {"date": "2026-10-19", "value": 1907.0},
        ]
        for api, kcal in ((as_alice, 412.34), (as_bob, 419.34)):
            energy = await _get(api, kind="active_kcal", **window)
            assert (energy["kind"], energy["days"]) == (
                "active_kcal",
                [{"date": "2026-10-18", "value": kcal}],
            )
        assert (await _get(as_bob, kind="steps", **{"from": "2026-10-17", "to": "2026-10-17"}))[
            "days"
        ] == []


async def test_of_two_sources_the_higher_total_is_read(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    await _put(sessionmaker, people.alice, [_steps("8214"), _steps("9800", NEXT_DAY)])
    await _put(sessionmaker, people.alice, [_steps("8300"), _steps("9700", NEXT_DAY)], EXPORT)
    await _put(sessionmaker, people.bob, [_steps("20000"), _steps("20000", NEXT_DAY)], EXPORT)
    async with signed_in(app, people.alice) as api:
        assert (await _get(api, kind="steps"))["days"] == [
            {"date": "2026-10-18", "value": 8300.0},
            {"date": "2026-10-19", "value": 9800.0},
        ]


async def test_the_default_range_is_90_days_up_to_the_caller_s_today(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    """The 30th in Istanbul and the 29th in Los Angeles, at one moment."""
    ends = [date(2026, 10, 31), date(2026, 10, 30), date(2026, 10, 29)]
    starts = [date(2026, 8, 2), date(2026, 8, 1), date(2026, 7, 31)]
    for user in (people.alice, people.bob):
        await _put(sessionmaker, user, [_steps("8214", day) for day in (*ends, *starts)])
    async with signed_in(app, people.alice) as as_alice, signed_in(app, people.bob) as as_bob:
        mine = await _get(as_alice, kind="steps")
        assert (mine["from"], mine["to"]) == ("2026-08-02", "2026-10-30")
        assert [d["date"] for d in mine["days"]] == ["2026-08-02", "2026-10-29", "2026-10-30"]
        theirs = await _get(as_bob, kind="steps")
        assert (theirs["from"], theirs["to"]) == ("2026-08-01", "2026-10-29")
        assert [d["date"] for d in theirs["days"]] == ["2026-08-01", "2026-08-02", "2026-10-29"]
        # One end left out: the other one is the caller's.
        assert await _get(as_alice, kind="steps", to="2026-10-29") == theirs
        since = await _get(as_alice, kind="steps", **{"from": "2026-10-30"})
        assert [d["date"] for d in since["days"]] == ["2026-10-30"]


async def test_a_user_without_totals_has_no_days(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], people: People
) -> None:
    await _put(sessionmaker, people.bob, [_steps("8214")])
    async with signed_in(app, people.alice) as api:
        assert (await _get(api, kind="steps"))["days"] == []


@pytest.mark.parametrize(
    ("params", "status"),
    [
        ({"kind": "steps", "from": "2026-10-19", "to": "2026-10-18"}, 400),
        ({"kind": "steps", "from": "2026-10-31"}, 400),  # `to` is the caller's today, the 30th
        ({}, 422),
        ({"kind": "weight"}, 422),
        ({"kind": "steps", "to": "18.10.2026"}, 422),
    ],
    ids=["to before from", "from after today", "no kind", "another kind", "no date"],
)
async def test_what_the_route_refuses(
    app: FastAPI, people: People, params: dict[str, str], status: int
) -> None:
    async with signed_in(app, people.alice) as api:
        response = await api.get(TOTALS, params=params)
    assert response.status_code == status
    if status == 400:
        assert response.json() == {"detail": "`to` is before `from`"}


async def test_the_first_and_the_last_date_there_is(app: FastAPI, people: People) -> None:
    """89 days before the fifth day there is are no date: the range starts at the first one."""
    async with signed_in(app, people.alice) as api:
        first = await _get(api, kind="steps", to="0001-01-05")
        last = await _get(api, kind="steps", to="9999-12-31")
    assert (first["from"], first["to"], first["days"]) == ("0001-01-01", "0001-01-05", [])
    assert (last["from"], last["days"]) == ("9999-10-03", [])
