"""P9.6, ADR 0046 (row A of docs/log/P9.6-brief.md): `GET /v1/nutrition/tdee` from stored rows.

Two users throughout (ADR 0035), far apart: Alice lives in Tokyo (UTC+9), Bob in Los Angeles (UTC-8
in December). At `NOW` both have Sunday 13 December 2026, so their last complete day is the 12th.
Days are numbered as in `test_expenditure.py`: day 21 is the 12th, day 1 the 22nd of November, and
day -20 the first that an estimate reads. Invented users and values only.
"""

from collections.abc import AsyncIterator, Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_strava.clock import FakeClock
from tests.support.accounts import Account, client, create_user, signed_in
from tests.support.stats_data import Seeder
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.body.models import MeasurementKind, MeasurementSource
from trainsync.modules.body.repository import BodyMeasurementRepository
from trainsync.modules.nutrition.models import Food
from trainsync.modules.nutrition.tdee import read_expenditure

TDEE = "/v1/nutrition/tdee"
NOW = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)
LAST_DAY = date(2026, 12, 12)
TOKYO, LOS_ANGELES = ZoneInfo("Asia/Tokyo"), ZoneInfo("America/Los_Angeles")
DAYS, ALL_DAYS = range(1, 22), range(-20, 22)
# BMR at 80.00 kg: 10 x 80 + 6.25 x 180 - 5 x 35 + 5 = 1755.0
ALICE = {"sex": "male", "birth_year": 1991, "height_cm": 180, "activity_baseline": "light"}
BOB = {"sex": "female", "birth_year": 1996, "height_cm": 168, "activity_baseline": "light"}

type Sessions = async_sessionmaker[AsyncSession]


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(NOW)


@pytest.fixture
async def app(integration_settings: Settings, clock: FakeClock) -> AsyncIterator[FastAPI]:
    app = create_app(integration_settings)
    app.state.clock = clock.now
    async with LifespanManager(app):
        yield app


@pytest.fixture
async def alice(sessionmaker: Sessions) -> Account:
    return await create_user(sessionmaker, "alice@example.com", timezone=TOKYO.key)


@pytest.fixture
async def bob(sessionmaker: Sessions) -> Account:
    return await create_user(sessionmaker, "bob@example.com", timezone=LOS_ANGELES.key)


def day(number: int) -> date:
    return LAST_DAY + timedelta(days=number - 21)


async def _store(
    sessionmaker: Sessions, user: Account, kcal: Mapping[int, int], kg: Mapping[int, float]
) -> None:
    """One meal a day and one weight a day, as day entries at noon."""
    zone = TOKYO if user.email.startswith("alice") else LOS_ANGELES
    async with sessionmaker.begin() as session:
        seeder = Seeder(session, user.id, zone=zone)
        for number, eaten in kcal.items():  # a food of 100 kcal per 100 g
            await seeder.meal(day(number), kcal_100g=100, grams=eaten)
        for number, value in kg.items():
            seeder.weight(day(number), value)


async def _get(api: httpx.AsyncClient) -> dict[str, Any]:
    response = await api.get(TDEE)
    assert response.status_code == 200, response.text
    answer: dict[str, Any] = response.json()
    return answer


async def _profile(api: httpx.AsyncClient, profile: dict[str, Any]) -> None:
    response = await api.put("/v1/nutrition/profile", json=profile)
    assert response.status_code == 200, response.text


def _window(
    last: int,
    days: int,
    logged: int,
    weights: int,
    numbers: tuple[float, float, float] | None,
    gap: str | None = None,
    partly: int = 0,
) -> dict[str, Any]:
    intake, change, tdee = numbers or (None, None, None)
    return {
        "first_day": day(last - days + 1).isoformat(),
        "last_day": day(last).isoformat(),
        "days": days,
        "logged_days": logged,
        "partly_logged_days": partly,
        "weights": weights,
        "mean_intake_kcal": intake,
        "weight_change_kg_per_week": change,
        "tdee_kcal": tdee,
        "gap": gap,
    }


# Alice, six weeks at 80.00 kg. Each window is the mean of three weeks, the oldest first:
# (3000 + 2400 + 2700) / 3 = 2700, (2400 + 2700 + 2100) / 3 = 2400, (2700 + 2100 + 2850) / 3 = 2550,
# (2100 + 2850 + 2250) / 3 = 2400. Smoothed: 2600, 2583.33, 2522.2.
WEEKS = (3000, 2400, 2700, 2100, 2850, 2250)
ALICE_KCAL = {n: WEEKS[(n + 20) // 7] for n in ALL_DAYS}
ALICE_KG = dict.fromkeys(ALL_DAYS, 80.0)
ALICE_ANSWER = {
    "status": "ok",
    "gap": None,
    "as_of": "2026-12-12",
    "tdee_kcal": 2522.2,
    "bmr_kcal": 1755.0,
    "trend_kg": 80.0,
    "logged_day_kcal": 1404.0,
    "windows": [
        _window(21, 21, 21, 21, (2400.0, 0.0, 2400.0)),
        _window(14, 21, 21, 21, (2550.0, 0.0, 2550.0)),
        _window(7, 21, 21, 21, (2400.0, 0.0, 2400.0)),
        _window(0, 21, 21, 21, (2700.0, 0.0, 2700.0)),
    ],
}

# Bob, three weeks from 62.00 to 61.00 kg by 0.05 a day, 1500 kcal on 20 days and 600 on day 4:
# 1500 + 0.05 x 7700 = 1885, in the window of 14 days too.
# The trend ends 0.45 x (1 - 0.9^20) = 0.395 above the weight, at 61.40, so the BMR is
# 10 x 61.40 + 6.25 x 168 - 5 x 30 - 161 = 1353.0 (1349.0 from the latest weight) and a logged day
# 0.8 x 1353 = 1082.4.
BOB_KCAL = dict.fromkeys(DAYS, 1500) | {4: 600}
BOB_KG = {n: 62.0 - 0.05 * (n - 1) for n in DAYS}
BOB_ANSWER = {
    "status": "ok",
    "gap": None,
    "as_of": "2026-12-12",
    "tdee_kcal": 1885.0,
    "bmr_kcal": 1353.0,
    "trend_kg": 61.4,
    "logged_day_kcal": 1082.4,
    "windows": [
        _window(21, 21, 20, 21, (1500.0, -0.35, 1885.0), partly=1),
        _window(14, 14, 13, 14, (1500.0, -0.35, 1885.0), partly=1),
        _window(7, 21, 6, 7, None, "not_enough_logged_days", partly=1),
        _window(0, 21, 0, 0, None, "not_enough_logged_days"),
    ],
}


async def test_each_user_gets_the_estimate_of_their_own_rows(
    app: FastAPI, sessionmaker: Sessions, alice: Account, bob: Account
) -> None:
    await _store(sessionmaker, alice, ALICE_KCAL, ALICE_KG)
    await _store(sessionmaker, bob, BOB_KCAL, BOB_KG)
    async with signed_in(app, alice) as as_alice, signed_in(app, bob) as as_bob:
        await _profile(as_alice, ALICE)
        await _profile(as_bob, BOB)
        assert await _get(as_alice) == ALICE_ANSWER
        assert await _get(as_bob) == BOB_ANSWER


async def test_nobody_gets_an_estimate_without_signing_in(app: FastAPI) -> None:
    async with client(app) as anonymous:
        assert (await anonymous.get(TDEE)).status_code == 401


@pytest.mark.parametrize(
    ("profile", "weighed", "kcal", "gap", "trend", "windows"),
    [
        (False, [], 2200, "no_profile", None, 0),
        (False, DAYS, 2200, "no_profile", 80.0, 0),
        (True, [22], 2200, "no_body_weight", None, 0),  # weighed today for the first time
        (True, DAYS, None, "not_enough_logged_days", 80.0, 4),
        (True, [1, 8, 15], 2200, "not_enough_weights", 80.0, 4),
        (True, DAYS, 1500, "out_of_range", 80.0, 4),  # below 1.2 x 1755 = 2106
    ],
    ids=["nothing", "no profile", "no weight", "no log", "three weights", "out of range"],
)
async def test_what_is_missing_is_named_and_nothing_is_guessed(
    app: FastAPI,
    sessionmaker: Sessions,
    alice: Account,
    bob: Account,
    profile: bool,
    weighed: Iterable[int],
    kcal: int | None,
    gap: str,
    trend: float | None,
    windows: int,
) -> None:
    """Bob has all that Alice lacks."""
    log = {} if kcal is None else dict.fromkeys(DAYS, kcal)
    await _store(sessionmaker, alice, log, dict.fromkeys(weighed, 80.0))
    await _store(sessionmaker, bob, BOB_KCAL, BOB_KG)
    async with signed_in(app, alice) as as_alice, signed_in(app, bob) as as_bob:
        await _profile(as_bob, BOB)
        if profile:
            await _profile(as_alice, ALICE)
        answer = await _get(as_alice)
    bmr = (1755.0, 1404.0) if windows else (None, None)
    assert {k: v for k, v in answer.items() if k != "windows"} == {
        "status": "insufficient_data",
        "gap": gap,
        "as_of": "2026-12-12",
        "tdee_kcal": None,
        "bmr_kcal": bmr[0],
        "trend_kg": trend,
        "logged_day_kcal": bmr[1],
    }
    assert len(answer["windows"]) == windows
    if gap == "out_of_range":  # the windows keep their numbers
        assert answer["windows"][0] == _window(21, 21, 21, 21, (1500.0, 0.0, 1500.0))
    elif windows:
        assert (answer["windows"][0]["gap"], answer["windows"][0]["tdee_kcal"]) == (gap, None)


async def test_a_day_s_estimate_does_not_depend_on_when_it_is_asked_for(
    app: FastAPI, sessionmaker: Sessions, clock: FakeClock, alice: Account
) -> None:
    await _store(sessionmaker, alice, ALICE_KCAL, ALICE_KG)
    async with signed_in(app, alice) as api:
        await _profile(api, ALICE)
        first = await _get(api)
        assert await _get(api) == first
        # Three days later, with more food and other weights.
        later = range(22, 25)
        await _store(sessionmaker, alice, dict.fromkeys(later, 4000), dict.fromkeys(later, 90.0))
        clock.advance(3 * 86_400)
        next_one = await _get(api)
    assert next_one["as_of"] == "2026-12-15"
    assert next_one["tdee_kcal"] != first["tdee_kcal"]
    async with sessionmaker() as session:
        again = await read_expenditure(session, alice.id, TOKYO, LAST_DAY)
    assert (again.trend, again.bmr) == (Decimal("80.00"), Decimal("1755.0"))
    assert again.estimate.tdee == Decimal("2522.2")


async def test_a_food_edited_later_changes_no_estimate(
    app: FastAPI, sessionmaker: Sessions, bob: Account
) -> None:
    await _store(sessionmaker, bob, BOB_KCAL, BOB_KG)
    async with sessionmaker() as session:
        food = await session.scalar(select(Food.id).where(Food.user_id == bob.id))
    async with signed_in(app, bob) as api:
        await _profile(api, BOB)
        edited = await api.patch(f"/v1/nutrition/foods/{food}", json={"kcal_100g": 150})
        assert edited.status_code == 200, edited.text
        assert await _get(api) == BOB_ANSWER


@pytest.mark.parametrize(
    "now",
    [
        # Tokyo 2026-12-13 01:30, Los Angeles 2026-12-12 08:30: the last UTC day is the 11th.
        datetime(2026, 12, 12, 16, 30, tzinfo=UTC),
        # Tokyo 2026-12-13 13:00, Los Angeles 2026-12-12 20:00: the last UTC day is the 12th.
        datetime(2026, 12, 13, 4, 0, tzinfo=UTC),
    ],
    ids=["16:30 UTC", "04:00 UTC"],
)
async def test_the_days_are_the_user_s_and_end_yesterday(
    app: FastAPI,
    sessionmaker: Sessions,
    clock: FakeClock,
    alice: Account,
    bob: Account,
    now: datetime,
) -> None:
    """Alice's last day is the 12th (day 21) and Bob's the 11th (day 20). Each has a weight on it
    at an hour that is another day in UTC, and has eaten 4000 kcal on the day that is still open."""
    clock.set(now)
    # 80.00 kg up to the day before the last one, 2400 kcal a day up to the last one.
    for user, last in ((alice, 21), (bob, 20)):
        kcal = dict.fromkeys(range(last - 41, last + 1), 2400) | {last + 1: 4000}
        await _store(sessionmaker, user, kcal, dict.fromkeys(range(last - 41, last), 80.0))
    weights = [
        (alice, datetime(2026, 12, 12, 7, 0, tzinfo=TOKYO), "81.00"),  # the 11th, 22:00 UTC
        (bob, datetime(2026, 12, 11, 21, 0, tzinfo=LOS_ANGELES), "79.00"),  # the 12th, 05:00 UTC
    ]
    async with sessionmaker.begin() as session:
        for user, at, kg in weights:
            await BodyMeasurementRepository(session, user.id).put_sample(
                MeasurementKind.WEIGHT, at, Decimal(kg), MeasurementSource.MANUAL
            )
    async with signed_in(app, alice) as as_alice, signed_in(app, bob) as as_bob:
        await _profile(as_alice, ALICE)
        await _profile(as_bob, ALICE)
        answers = {"Tokyo": await _get(as_alice), "Los Angeles": await _get(as_bob)}
    assert {zone: (a["as_of"], a["trend_kg"]) for zone, a in answers.items()} == {
        "Tokyo": ("2026-12-12", 80.1),  # 80 + 0.1 x (81 - 80)
        "Los Angeles": ("2026-12-11", 79.9),
    }
    for a in answers.values():
        latest = a["windows"][0]
        assert (latest["last_day"], latest["logged_days"], latest["weights"]) == (
            a["as_of"],
            21,
            21,
        )
        assert (latest["mean_intake_kcal"], a["tdee_kcal"]) == (2400.0, 2400.0)
