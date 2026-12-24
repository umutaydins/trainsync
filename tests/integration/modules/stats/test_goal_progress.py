"""P9.1, ADR 0042: `GET /v1/goals/{goal_id}/progress`, the progress of all five kinds of goal
(`docs/log/P9.1-brief.md`, plan 3.5, answers A2, A7, A9 and A28).

A kind's series as of a day: the trend weight or trend body fat on the days with a value in the 28
days ending that day (current: the trend on that day, carried forward); the best e1RM of the
goal's exercise per local day of the same 28 days, over working sets of 1 to
`STATS_E1RM_MAX_REPS` reps (current: the last point); the tonnage of working sets or the distance
of the `run` group per ISO week of the 8 complete weeks before that day's week, a week without
data counting 0 (current: the last of them). A least-squares line through it gives the rate, the
value at the target date and the day the target is reached; `start` is the series as of the local
day the goal was created. Each fixture's arithmetic is written out below, not taken from the code
under test. Alice lives in Istanbul (UTC+3), Bob in Los Angeles; Bob's rows sit in Alice's windows
and never move her progress. Invented users and values only.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_strava.clock import FakeClock
from tests.support.accounts import Account, client, create_user, signed_in
from tests.support.factories import create_athlete
from tests.support.hevy_links import builtin_id
from tests.support.stats_data import Lift, Seeder
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app

GOALS = "/v1/goals"
IST = ZoneInfo("Europe/Istanbul")
CREATED = datetime(2026, 10, 1, 8, 0, tzinfo=UTC)  # Thursday 10-01: 11:00 in Istanbul
NOW = datetime(2026, 10, 29, 10, 0, tzinfo=UTC)  # Thursday 10-29: 13:00 in Istanbul, 03:00 in LA
BENCH, SQUAT = "bench-press", "back-squat"


def _day(month: int, day: int) -> date:
    return date(2026, month, day)


def _at(day: date, hour: int, zone: ZoneInfo = IST) -> datetime:
    return datetime.combine(day, time(hour), tzinfo=zone)


@asynccontextmanager
async def _started(settings: Settings, clock: FakeClock) -> AsyncIterator[FastAPI]:
    app = create_app(settings)
    app.state.clock = clock.now
    async with LifespanManager(app):
        yield app


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(NOW)


@pytest.fixture
async def app(integration_settings: Settings, clock: FakeClock) -> AsyncIterator[FastAPI]:
    async with _started(integration_settings, clock) as app:
        yield app


@pytest.fixture
async def alice(sessionmaker: async_sessionmaker[AsyncSession]) -> Account:
    return await create_user(sessionmaker, "alice@example.com", timezone="Europe/Istanbul")


@pytest.fixture
async def bob(sessionmaker: async_sessionmaker[AsyncSession]) -> Account:
    return await create_user(sessionmaker, "bob@example.com", timezone="America/Los_Angeles")


async def _ok(response: httpx.Response, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


async def _goal(
    api: httpx.AsyncClient, clock: FakeClock, body: dict[str, Any], created: datetime
) -> int:
    """A goal created at `created` (the clock's time is its `created_at`), the clock back at NOW."""
    clock.set(created)
    goal = await _ok(await api.post(GOALS, json=body), 201)
    clock.set(NOW)
    return int(goal["id"])


async def _progress(api: httpx.AsyncClient, goal_id: int) -> dict[str, Any]:
    return await _ok(await api.get(f"{GOALS}/{goal_id}/progress"))


async def _measure(api: httpx.AsyncClient, kind: str, value: float, at: datetime) -> None:
    body = {"kind": kind, "value": value, "measured_at": at.isoformat()}
    await _ok(await api.put("/v1/body/measurements", json=body), 201)


def _points(*pairs: tuple[date, float]) -> list[dict[str, Any]]:
    return [{"date": d.isoformat(), "value": v} for d, v in pairs]


def _weeks(first_monday: date, values: list[float]) -> list[dict[str, Any]]:
    mondays = [first_monday + timedelta(weeks=i) for i in range(len(values))]
    return _points(*zip(mondays, values, strict=True))


WEIGHTS = [
    (_day(10, 1), 80.00),
    (_day(10, 2), 81.00),
    (_day(10, 4), 79.00),
    (_day(10, 8), 79.90),
    (_day(10, 9), 80.50),
    (_day(10, 29), 78.00),
]


async def test_a_weight_goal_follows_the_trend_weight(
    app: FastAPI, clock: FakeClock, alice: Account, bob: Account
) -> None:
    # Fixture (a) of plan 3.5. The trend (alpha 0.1, `tests/unit/modules/body/test_trend.py`):
    # 10-01 80.00; 10-02 80.100; 10-04 79.9900; 10-08 79.98100; 10-09 80.032900;
    # 10-29 80.032900 + 0.1 x (78.00 - 80.032900) = 79.8296100.
    # Points: the days with a weight in 10-02 .. 10-29 (10-01 is the 29th day back): x = 0, 2, 6,
    # 7, 27; mean x = 8.4; mean y = 79.986702; Sxx = 465.2; Sxy = -3.945714;
    # slope = -0.0084817584 kg a day, rate -0.0593723 -> -0.06 kg a week.
    # start = the trend on 10-01 = 80.00; current = 79.8296100 -> 79.83;
    # progress = (80.00 - 79.82961) / (80.00 - 78.00) x 100 = 8.5195 -> 8.5 %;
    # projected value on 12-31 = 79.82961 - 0.0084817584 x 63 = 79.2952592 -> 79.30 (on track:
    # no); projected date = 10-29 + ceil((78 - 79.82961) / -0.0084817584 = 215.71) = 2027-06-02.
    async with signed_in(app, alice) as as_alice:
        body = {"kind": "weight", "target": 78, "target_date": "2026-12-31"}
        goal_id = await _goal(as_alice, clock, body, CREATED)
        for day, kg in WEIGHTS:
            await _measure(as_alice, "weight", kg, _at(day, 7))
    async with signed_in(app, bob) as as_bob:  # the same instants, other weights
        for day, kg in WEIGHTS:
            await _measure(as_bob, "weight", round(kg - 20, 2), _at(day, 7))
        assert (await as_bob.get(f"{GOALS}/{goal_id}/progress")).status_code == 404

    async with signed_in(app, alice) as as_alice:
        assert await _progress(as_alice, goal_id) == {
            "goal_id": goal_id,
            "kind": "weight",
            "unit": "kg",
            "as_of": "2026-10-29",
            "status": "ok",
            "target": 78.0,
            "target_date": "2026-12-31",
            "start": 80.0,
            "current": 79.83,
            "progress_pct": 8.5,
            "rate_per_week": -0.06,
            "projected_value": 79.3,
            "projected_date": "2027-06-02",
            "on_track": False,
            "points": _points(
                (_day(10, 2), 80.1),
                (_day(10, 4), 79.99),
                (_day(10, 8), 79.98),
                (_day(10, 9), 80.03),
                (_day(10, 29), 79.83),
            ),
        }


async def test_a_body_fat_goal_follows_the_trend_of_the_daily_body_fat(
    app: FastAPI, clock: FakeClock, alice: Account, bob: Account
) -> None:
    # The trend (alpha 0.1) of the daily body fat: 10-01 20.0; 10-10 20.0 + 0.1 x 1.0 = 20.10;
    # 10-20 20.10 + 0.1 x (19.0 - 20.10) = 19.990; 10-29 19.990 + 0.1 x (18.0 - 19.990) = 19.7910.
    # Points in 10-02 .. 10-29: x = 0, 10, 19; mean x = 29 / 3; Sxx = (29^2 + 1^2 + 28^2) / 9
    # = 1626 / 9 = 180.667; Sxy = (-29 x 20.10 + 1 x 19.990 + 28 x 19.7910) / 3 = -8.762 / 3
    # = -2.920667; slope = -2.920667 / 180.667 = -0.0161661 % a day, rate -0.113162 -> -0.11.
    # start = 20.0 (10-01); current = 19.7910 -> 19.79;
    # progress = (20.0 - 19.791) / (20.0 - 17.5) x 100 = 8.36 -> 8.4 %;
    # projected value on 12-31 = 19.791 - 0.0161661 x 63 = 18.772539 -> 18.77 (on track: no);
    # projected date = 10-29 + ceil((17.5 - 19.791) / -0.0161661 = 141.72) = 10-29 + 142
    # = 2027-03-20.
    fats = [(_day(10, 1), 20.0), (_day(10, 10), 21.0), (_day(10, 20), 19.0), (_day(10, 29), 18.0)]
    async with signed_in(app, alice) as as_alice:
        body = {"kind": "body_fat_pct", "target": 17.5, "target_date": "2026-12-31"}
        goal_id = await _goal(as_alice, clock, body, CREATED)
        for day, pct in fats:
            await _measure(as_alice, "body_fat_pct", pct, _at(day, 7))
            await _measure(as_alice, "weight", 80.0, _at(day, 7))  # another kind: not in it
    async with signed_in(app, bob) as as_bob:
        for day, _ in fats:
            await _measure(as_bob, "body_fat_pct", 30.0, _at(day, 7))

    async with signed_in(app, alice) as as_alice:
        assert await _progress(as_alice, goal_id) == {
            "goal_id": goal_id,
            "kind": "body_fat_pct",
            "unit": "%",
            "as_of": "2026-10-29",
            "status": "ok",
            "target": 17.5,
            "target_date": "2026-12-31",
            "start": 20.0,
            "current": 19.79,
            "progress_pct": 8.4,
            "rate_per_week": -0.11,
            "projected_value": 18.77,
            "projected_date": "2027-03-20",
            "on_track": False,
            "points": _points((_day(10, 10), 20.1), (_day(10, 20), 19.99), (_day(10, 29), 19.79)),
        }


async def _seed_bench(
    sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    """Alice's bench press (Epley: kg x (1 + reps / 30), 0.01 kg; 1 rep is the weight itself):
    10-01 100 x 5 = 116.67; 10-02 a warm-up 140 x 3 (154.00 if it counted), 90 x 12 (126.00 if 12
    reps counted) and 102.5 x 3 = 112.75; 10-15 90 x 10 = 120.00 (at the cap) and 105 x 4 =
    119.00; 10-20 80 x 15 only (over the cap: no point); 10-29 110 x 4 = 124.67 and a back squat
    200 x 5 (another exercise). Bob's bench at the same instants: 150 x 5 = 175.00."""
    days = {
        _day(10, 1): [Lift(BENCH, 5, 100)],
        _day(10, 2): [Lift(BENCH, 3, 140, warmup=True), Lift(BENCH, 12, 90), Lift(BENCH, 3, 102.5)],
        _day(10, 15): [Lift(BENCH, 10, 90), Lift(BENCH, 4, 105)],
        _day(10, 20): [Lift(BENCH, 15, 80)],
        _day(10, 29): [Lift(BENCH, 4, 110), Lift(SQUAT, 5, 200)],
    }
    async with sessionmaker.begin() as session:
        mine, theirs = Seeder(session, alice.id, zone=IST), Seeder(session, bob.id)
        for day, lifts in days.items():
            await mine.workout(_at(day, 10), lifts)
            await theirs.workout(_at(day, 10), [Lift(BENCH, 5, 150)])


async def test_an_e1rm_goal_follows_the_best_e1rm_per_day(
    app: FastAPI,
    clock: FakeClock,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
) -> None:
    # Points: the best e1RM per day in 10-02 .. 10-29 (`_seed_bench`): 10-02 112.75, 10-15
    # 120.00, 10-29 124.67 (10-01 is outside, 10-20 has none). x = 0, 13, 27; mean x = 40 / 3;
    # Sxx = (40^2 + 1^2 + 41^2) / 9 = 3282 / 9 = 364.667;
    # Sxy = (-40 x 112.75 - 1 x 120.00 + 41 x 124.67) / 3 = 481.47 / 3 = 160.49;
    # slope = 160.49 / 364.667 = 0.4401005 kg a day, rate 3.0807 -> 3.08.
    # start = the best of 09-04 .. 10-01: 116.67; current = 124.67;
    # progress = (116.67 - 124.67) / (116.67 - 130) x 100 = 60.015 -> 60.0 %;
    # projected value on 12-31 = 124.67 + 0.4401005 x 63 = 152.39633 -> 152.40 (on track);
    # projected date = 10-29 + ceil((130 - 124.67) / 0.4401005 = 12.11) = 10-29 + 13 = 11-11.
    await _seed_bench(sessionmaker, alice, bob)
    bench = await builtin_id(sessionmaker, BENCH)
    async with signed_in(app, alice) as as_alice:
        body = {"kind": "e1rm", "target": 130, "target_date": "2026-12-31", "exercise_id": bench}
        goal_id = await _goal(as_alice, clock, body, CREATED)
        assert await _progress(as_alice, goal_id) == {
            "goal_id": goal_id,
            "kind": "e1rm",
            "unit": "kg",
            "as_of": "2026-10-29",
            "status": "ok",
            "target": 130.0,
            "target_date": "2026-12-31",
            "start": 116.67,
            "current": 124.67,
            "progress_pct": 60.0,
            "rate_per_week": 3.08,
            "projected_value": 152.4,
            "projected_date": "2026-11-11",
            "on_track": True,
            "points": _points((_day(10, 2), 112.75), (_day(10, 15), 120.0), (_day(10, 29), 124.67)),
        }


async def test_a_lift_that_does_not_move_gets_an_answer_without_a_date(
    app: FastAPI,
    clock: FakeClock,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
) -> None:
    # 40 kg x 10 on 10-26, 10-28 and 10-29: an e1RM of 40 x (1 + 10 / 30) = 53.33 each time. The
    # line through them rises by about 1e-30 kg a day, which rounding leaves, and 60 kg lies past
    # the calendar on it: the route answered 500 (P9.9). Bob lifts more each time.
    days = (_day(10, 26), _day(10, 28), _day(10, 29))
    async with sessionmaker.begin() as session:
        mine, theirs = Seeder(session, alice.id, zone=IST), Seeder(session, bob.id)
        for more, day in enumerate(days):
            await mine.workout(_at(day, 10), [Lift(BENCH, 10, 40)])
            await theirs.workout(_at(day, 10), [Lift(BENCH, 10, 40 + more)])
    bench = await builtin_id(sessionmaker, BENCH)
    async with signed_in(app, alice) as as_alice:
        body = {"kind": "e1rm", "target": 60, "target_date": "2026-12-31", "exercise_id": bench}
        goal_id = await _goal(as_alice, clock, body, _at(_day(10, 28), 12))
        assert await _progress(as_alice, goal_id) == {
            "goal_id": goal_id,
            "kind": "e1rm",
            "unit": "kg",
            "as_of": "2026-10-29",
            "status": "ok",
            "target": 60.0,
            "target_date": "2026-12-31",
            "start": 53.33,
            "current": 53.33,
            "progress_pct": 0.0,
            "rate_per_week": 0.0,
            "projected_value": 53.33,
            "projected_date": None,
            "on_track": False,
            "points": _points(*((day, 53.33) for day in days)),
        }


async def test_the_e1rm_cap_is_the_statistics_setting(
    integration_settings: Settings,
    clock: FakeClock,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
) -> None:
    # With STATS_E1RM_MAX_REPS = 12 the 12-rep set counts: 10-02's best is 90 x 12 = 126.00; the
    # 15-rep set of 10-20 still does not. x = 0, 13, 27 as before;
    # Sxy = (-40 x 126.00 - 1 x 120.00 + 41 x 124.67) / 3 = -48.53 / 3 = -16.17667;
    # slope = -16.17667 / 364.667 = -0.0443601 kg a day, rate -0.310521 -> -0.31: the line points
    # away from 130, so no projected date and not on track; projected value on 12-31
    # = 124.67 - 0.0443601 x 63 = 121.875311 -> 121.88.
    await _seed_bench(sessionmaker, alice, bob)
    bench = await builtin_id(sessionmaker, BENCH)
    settings = integration_settings.model_copy(update={"stats_e1rm_max_reps": 12})
    async with _started(settings, clock) as app, signed_in(app, alice) as as_alice:
        body = {"kind": "e1rm", "target": 130, "target_date": "2026-12-31", "exercise_id": bench}
        progress = await _progress(as_alice, await _goal(as_alice, clock, body, CREATED))
    assert progress["points"] == _points(
        (_day(10, 2), 126.0), (_day(10, 15), 120.0), (_day(10, 29), 124.67)
    )
    assert (progress["status"], progress["rate_per_week"], progress["projected_value"]) == (
        "ok",
        -0.31,
        121.88,
    )
    assert (progress["projected_date"], progress["on_track"]) == (None, False)


async def test_a_weekly_volume_goal_follows_the_tonnage_of_the_last_8_complete_weeks(
    app: FastAPI,
    clock: FakeClock,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
) -> None:
    # Tonnage = reps x kg of working sets, sets of 10 reps. As of Thursday 10-29 the weeks are
    # Mondays 08-31 .. 10-19; the week of 10-26 is left out. Per week: 08-31 4000 (Monday 08-31,
    # 4 x 100 kg; the warm-up 10 x 50 kg left out), 09-07 0, 09-14 4500, 09-21 5000, 09-28 5000,
    # 10-05 5500, 10-12 6000, 10-19 6500 (Sunday 10-25). Sunday 08-30's 5000 is in the week of
    # 08-24 (before the window) and Monday 10-26's 9000 in this week.
    # x = 0, 7, ..., 49; mean x = 24.5; Sxx = 2 x (24.5^2 + 17.5^2 + 10.5^2 + 3.5^2) = 2058;
    # Sxy = -24.5 x 4000 - 17.5 x 0 - 10.5 x 4500 - 3.5 x 5000 + 3.5 x 5000 + 10.5 x 5500
    #       + 17.5 x 6000 + 24.5 x 6500 = 176750;
    # slope = 176750 / 2058 = 85.884354 kg a day, rate 601.190476 -> 601.19.
    # Created Tuesday 09-01: start = the week of 08-24 = 5000; current = 6500;
    # progress = (5000 - 6500) / (5000 - 8000) x 100 = 50.0 %;
    # projected value on 12-28 = 6500 + 85.884354 x 70 = 12511.904762 -> 12511.90 (on track);
    # projected date = 10-19 + ceil(1500 / 85.884354 = 17.47) = 10-19 + 18 = 11-06.
    weeks = [
        (_day(8, 30), 100, 5),
        (_day(8, 31), 100, 4),
        (_day(9, 16), 90, 5),
        (_day(9, 23), 100, 5),
        (_day(9, 30), 100, 5),
        (_day(10, 7), 110, 5),
        (_day(10, 14), 120, 5),
        (_day(10, 25), 130, 5),
        (_day(10, 26), 150, 6),
    ]
    async with sessionmaker.begin() as session:
        mine, theirs = Seeder(session, alice.id, zone=IST), Seeder(session, bob.id)
        for day, kg, sets in weeks:
            lifts = [Lift(BENCH, 10, kg) for _ in range(sets)]
            if day == _day(8, 31):
                lifts.append(Lift(BENCH, 10, 50, warmup=True))
            await mine.workout(_at(day, 10), lifts)
            await theirs.workout(_at(day, 10), [Lift(BENCH, 10, 50), Lift(BENCH, 10, 50)])

    async with signed_in(app, alice) as as_alice:
        body = {"kind": "weekly_volume", "target": 8000, "target_date": "2026-12-28"}
        goal_id = await _goal(as_alice, clock, body, datetime(2026, 9, 1, 8, 0, tzinfo=UTC))
        assert await _progress(as_alice, goal_id) == {
            "goal_id": goal_id,
            "kind": "weekly_volume",
            "unit": "kg",
            "as_of": "2026-10-29",
            "status": "ok",
            "target": 8000.0,
            "target_date": "2026-12-28",
            "start": 5000.0,
            "current": 6500.0,
            "progress_pct": 50.0,
            "rate_per_week": 601.19,
            "projected_value": 12511.9,
            "projected_date": "2026-11-06",
            "on_track": True,
            "points": _weeks(
                _day(8, 31), [4000.0, 0.0, 4500.0, 5000.0, 5000.0, 5500.0, 6000.0, 6500.0]
            ),
        }


async def test_a_running_goal_follows_the_run_group_of_the_last_8_complete_weeks(
    app: FastAPI,
    clock: FakeClock,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
) -> None:
    # Fixture (b) of plan 3.5. The `run` group (Run, TrailRun, VirtualRun) of the activities that
    # `/v1/stats` counts, per week: 08-31 10 km (4 + 6; a 30 km ride left out), 09-07 12, 09-14 0,
    # 09-21 14, 09-28 15, 10-05 16 (a trail run), 10-12 18, 10-19 20 (Sunday 10-25; a deleted 50 km
    # run left out); Sunday 08-30's 9 km is before the window, Monday 10-26's 25 km in this week.
    # x = 0, 7, ..., 49; mean x = 24.5; Sxx = 2058;
    # Sxy = -24.5 x 10 - 17.5 x 12 - 10.5 x 0 - 3.5 x 14 + 3.5 x 15 + 10.5 x 16 + 17.5 x 18
    #       + 24.5 x 20 = 521.5; slope = 521.5 / 2058 = 0.2534014 km a day, rate 1.7738 -> 1.77.
    # Created on Monday 09-14 at 01:30 in Istanbul (still Sunday 09-13 in UTC, whose week before
    # would be 08-31's 10 km): start = the week of 09-07 = 12 km; current = 20 km;
    # progress = (12 - 20) / (12 - 30) x 100 = 44.44 -> 44.4 %;
    # projected value on 12-28 = 20 + 0.2534014 x 70 = 37.738095 -> 37.74 (on track);
    # projected date = 10-19 + ceil(10 / 0.2534014 = 39.46) = 10-19 + 40 = 11-28.
    runs = [
        (_day(8, 30), "Run", 9000),
        (_day(8, 31), "Run", 4000),
        (_day(9, 2), "Ride", 30000),
        (_day(9, 3), "Run", 6000),
        (_day(9, 9), "Run", 12000),
        (_day(9, 23), "Run", 14000),
        (_day(9, 30), "Run", 15000),
        (_day(10, 7), "TrailRun", 16000),
        (_day(10, 14), "Run", 18000),
        (_day(10, 25), "Run", 20000),
        (_day(10, 26), "Run", 25000),
    ]
    mine = await create_athlete(sessionmaker, 5201, user_id=alice.id)
    theirs = await create_athlete(sessionmaker, 5202, user_id=bob.id)
    async with sessionmaker.begin() as session:
        alice_seed = Seeder(session, alice.id, mine, zone=IST)
        bob_seed = Seeder(session, bob.id, theirs)
        for day, sport, metres in runs:
            alice_seed.activity(_at(day, 8), sport=sport, distance_m=metres)
            bob_seed.activity(_at(day, 8), distance_m=50000)
        alice_seed.activity(_at(_day(10, 22), 8), distance_m=50000).deleted_at = NOW

    async with signed_in(app, alice) as as_alice:
        body = {"kind": "running_km", "target": 30, "target_date": "2026-12-28"}
        goal_id = await _goal(as_alice, clock, body, datetime(2026, 9, 13, 22, 30, tzinfo=UTC))
        assert await _progress(as_alice, goal_id) == {
            "goal_id": goal_id,
            "kind": "running_km",
            "unit": "km",
            "as_of": "2026-10-29",
            "status": "ok",
            "target": 30.0,
            "target_date": "2026-12-28",
            "start": 12.0,
            "current": 20.0,
            "progress_pct": 44.4,
            "rate_per_week": 1.77,
            "projected_value": 37.74,
            "projected_date": "2026-11-28",
            "on_track": True,
            "points": _weeks(_day(8, 31), [10.0, 12.0, 0.0, 14.0, 15.0, 16.0, 18.0, 20.0]),
        }


async def test_the_user_s_zone_decides_the_day_and_the_iso_week(
    app: FastAPI,
    clock: FakeClock,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
) -> None:
    # Now is Sunday 10-25 22:00 UTC: Monday 10-26 01:00 in Istanbul (UTC+3), Sunday 15:00 in Los
    # Angeles (UTC-7). Alice and Bob have runs and single bench sets at the same instants:
    #   runs  10-11 22:30Z 6 km   Istanbul Mon 10-12 | LA Sun 10-11
    #         10-18 22:30Z 10 km  Istanbul Mon 10-19 | LA Sun 10-18
    #         10-25 21:30Z 7 km   Istanbul Mon 10-26 | LA Sun 10-25
    #   bench 09-28 20:30Z 100 kg Istanbul 09-28 23:30 | LA 09-28
    #         09-28 22:30Z 102 kg Istanbul 09-29 01:30 | LA 09-28
    #         10-25 21:30Z 104 kg Istanbul 10-26 00:30 | LA 10-25
    # Alice: as of 10-26, weeks 08-31 .. 10-19 (6 km in 10-12, 10 km in 10-19, the 7 km in her
    # current week), days 09-29 .. 10-26 (100 kg on 09-28 is the 29th day back).
    # Bob: as of 10-25, weeks 08-24 .. 10-12 (6 km in 10-05, 10 km in 10-12, the 7 km in his
    # current week), days 09-28 .. 10-25 (100 and 102 kg on one day: 102).
    runs = [
        (datetime(2026, 10, 11, 22, 30, tzinfo=UTC), 6000),
        (datetime(2026, 10, 18, 22, 30, tzinfo=UTC), 10000),
        (datetime(2026, 10, 25, 21, 30, tzinfo=UTC), 7000),
    ]
    sets = [
        (datetime(2026, 9, 28, 20, 30, tzinfo=UTC), 100),
        (datetime(2026, 9, 28, 22, 30, tzinfo=UTC), 102),
        (datetime(2026, 10, 25, 21, 30, tzinfo=UTC), 104),
    ]
    bench = await builtin_id(sessionmaker, BENCH)
    goals: dict[str, tuple[int, int]] = {}
    for account, strava_id in ((alice, 5301), (bob, 5302)):
        athlete = await create_athlete(sessionmaker, strava_id, user_id=account.id)
        async with sessionmaker.begin() as session:
            seed = Seeder(session, account.id, athlete)
            for instant, metres in runs:
                seed.activity(instant, distance_m=metres)
            for instant, kg in sets:  # one set, completed a minute after the workout starts
                await seed.workout(instant - timedelta(minutes=1), [Lift(BENCH, 1, kg)])
        async with signed_in(app, account) as api:
            running = await _goal(api, clock, {"kind": "running_km", "target": 30}, CREATED)
            body = {"kind": "e1rm", "target": 130, "exercise_id": bench}
            goals[account.email] = (running, await _goal(api, clock, body, CREATED))

    clock.set(datetime(2026, 10, 25, 22, 0, tzinfo=UTC))
    zeros = [0.0] * 6
    async with signed_in(app, alice) as as_alice:
        running, e1rm = goals[alice.email]
        weekly = await _progress(as_alice, running)
        assert (weekly["as_of"], weekly["current"]) == ("2026-10-26", 10.0)
        assert weekly["points"] == _weeks(_day(8, 31), [*zeros, 6.0, 10.0])
        daily = await _progress(as_alice, e1rm)
        assert (daily["as_of"], daily["current"]) == ("2026-10-26", 104.0)
        assert daily["points"] == _points((_day(9, 29), 102.0), (_day(10, 26), 104.0))
    async with signed_in(app, bob) as as_bob:
        running, e1rm = goals[bob.email]
        weekly = await _progress(as_bob, running)
        assert (weekly["as_of"], weekly["current"]) == ("2026-10-25", 10.0)
        assert weekly["points"] == _weeks(_day(8, 24), [*zeros, 6.0, 10.0])
        daily = await _progress(as_bob, e1rm)
        assert (daily["as_of"], daily["current"]) == ("2026-10-25", 104.0)
        assert daily["points"] == _points((_day(9, 28), 102.0), (_day(10, 25), 104.0))


async def test_too_little_data_answers_insufficient_data_without_a_projection(
    app: FastAPI, clock: FakeClock, alice: Account
) -> None:
    nothing = {
        "progress_pct": None,
        "rate_per_week": None,
        "projected_value": None,
        "projected_date": None,
        "on_track": None,
    }
    async with signed_in(app, alice) as as_alice:
        body = {"kind": "weight", "target": 70, "target_date": "2026-12-31"}
        weight = await _goal(as_alice, clock, body, CREATED)
        empty = await _progress(as_alice, weight)
        assert empty == {
            **empty,
            **nothing,
            "status": "insufficient_data",
            "start": None,
            "current": None,
            "points": [],
        }

        # One weigh-in, after the goal was set: a current value and no start, but no line.
        await _measure(as_alice, "weight", 79.5, _at(_day(10, 20), 7))
        one = await _progress(as_alice, weight)
        assert one == {
            **one,
            **nothing,
            "status": "insufficient_data",
            "start": None,
            "current": 79.5,
            "points": _points((_day(10, 20), 79.5)),
        }

        # No run at all: 8 weeks of 0 hold no data. Start and current are 0, so the progress is
        # (0 - 0) / (0 - 30) x 100 = 0, written 0.0 (not -0.0).
        running = await _goal(as_alice, clock, {"kind": "running_km", "target": 30}, CREATED)
        response = await as_alice.get(f"{GOALS}/{running}/progress")
        runs = await _ok(response)
        assert runs == {
            **runs,
            **nothing,
            "progress_pct": 0.0,
            "status": "insufficient_data",
            "start": 0.0,
            "current": 0.0,
            "points": _weeks(_day(8, 31), [0.0] * 8),
        }
        assert '"progress_pct":0.0,' in response.text


async def test_only_the_owner_reads_a_goal_s_progress(
    app: FastAPI, clock: FakeClock, alice: Account, bob: Account
) -> None:
    async with signed_in(app, alice) as as_alice:
        goal_id = await _goal(as_alice, clock, {"kind": "weight", "target": 70}, CREATED)
        assert (await as_alice.get(f"{GOALS}/{goal_id}/progress")).status_code == 200
    async with signed_in(app, bob) as as_bob:
        for path in (f"{GOALS}/{goal_id}/progress", f"{GOALS}/987654/progress"):
            response = await as_bob.get(path)
            assert response.status_code == 404, path
            assert response.json() == {"detail": "goal not found"}
    async with client(app) as anonymous:
        assert (await anonymous.get(f"{GOALS}/{goal_id}/progress")).status_code == 401
