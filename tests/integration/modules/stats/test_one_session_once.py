"""P9.15 spec item 7, ADR 0040 "One session once" (A3, A12 of docs/log/P9.15-brief.md): a gym
session that is a Hevy workout and its Strava strength twin counts once in the heatmap and in the
`active_minutes` series, as the workout with its own minutes; an activity that any workout of the
user links to (a Hevy workout's, or an app workout's as the demo seed writes them) is left out of
`consistency.training_days`. Without a link nothing changes: an activity of another sport, a
strength activity outside `HEVY_STRAVA_MATCH_MINUTES` and an activity that only another user's
workout names still count on their own. The endurance block keeps the twin (its distance, heart
rate and calories exist only there). A cached year shows a link written after it was cached
(ADR 0038). Everything is read through the API, for two users with other figures (ADR 0035).

The links are written as the Hevy import writes them: the apply links a twin that Strava stored
first, and the match job `hevy_match_activities` links one that Strava stores later."""

import itertools
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, create_user, signed_in
from tests.support.factories import create_athlete
from tests.support.hevy_connections import connect_hevy
from tests.support.hevy_workouts import hevy_workout_json
from trainsync.core.crypto import TokenCipher
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.integrations.hevy.models import Workout as HevyWorkout
from trainsync.modules.activities.models import Activity
from trainsync.modules.hevy.apply import apply_updated
from trainsync.modules.hevy.match import match_activities
from trainsync.modules.training.models import Workout

NOW = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)
DAY = date(2026, 11, 2)
T = datetime(2026, 11, 2, 10, 0, tzinfo=UTC)  # a session's start; the users are on UTC
WINDOW = timedelta(minutes=20)  # `HEVY_STRAVA_MATCH_MINUTES`' default
_strava_ids = itertools.count(960_001)
_hevy_ids = (f"0d3c2b1a-0000-4000-8000-{n:012x}" for n in itertools.count(0x5E0001))


@dataclass(frozen=True, slots=True)
class Lifter:
    """A user connected to Hevy, with a Strava athlete."""

    account: Account
    athlete_id: int


@pytest.fixture
async def app(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(integration_settings)
    app.state.clock = lambda: NOW
    async with LifespanManager(app):
        yield app


@pytest.fixture
def cipher(integration_settings: Settings) -> TokenCipher:
    return TokenCipher.from_settings(integration_settings)


async def _lifter(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, email: str, n: int
) -> Lifter:
    user = await create_user(sessionmaker, email)
    await connect_hevy(
        sessionmaker, cipher, user.id, hevy_user_id=f"hevy-user-{n}", key=f"fake-hevy-key-{n}"
    )
    return Lifter(user, await create_athlete(sessionmaker, 8100 + n, user_id=user.id))


@pytest.fixture
async def alice(sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher) -> Lifter:
    return await _lifter(sessionmaker, cipher, "alice@example.com", 1)


@pytest.fixture
async def bob(sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher) -> Lifter:
    return await _lifter(sessionmaker, cipher, "bob@example.com", 2)


def _iso(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


async def _activity(
    sessionmaker: async_sessionmaker[AsyncSession],
    lifter: Lifter,
    start: datetime,
    minutes: int,
    sport: str = "WeightTraining",
) -> int:
    """A Strava activity of the user's as `sync` stores it; its Strava id."""
    strava_id = next(_strava_ids)
    async with sessionmaker.begin() as session:
        session.add(
            Activity(
                user_id=lifter.account.id,
                strava_activity_id=strava_id,
                athlete_id=lifter.athlete_id,
                name=f"{sport} {strava_id}",
                sport_type=sport,
                start_date=start,
                distance_m=0.0,
                moving_time_s=minutes * 60,
                elapsed_time_s=minutes * 60,
                elevation_gain_m=0.0,
                average_heartrate=None,
                raw={"id": strava_id},
            )
        )
    return strava_id


async def _hevy(
    sessionmaker: async_sessionmaker[AsyncSession], lifter: Lifter, start: datetime, minutes: int
) -> int:
    """A Hevy workout applied as the import applies it (which links a twin stored before it);
    its `workouts.id`."""
    end = start + timedelta(minutes=minutes)
    workout = HevyWorkout.model_validate(
        hevy_workout_json(
            next(_hevy_ids),
            start=_iso(start),
            end=_iso(end),
            updated_at=_iso(end + timedelta(minutes=1)),
        )
    )
    applied = await apply_updated(
        sessionmaker, lifter.account.id, workout, NOW, match_window=WINDOW
    )
    assert applied.inserted is not None
    return applied.inserted.workout_id


async def _link(sessionmaker: async_sessionmaker[AsyncSession], workout_id: int) -> int | None:
    async with sessionmaker() as session:
        found: int | None = await session.scalar(
            select(Workout.strava_activity_id).where(Workout.id == workout_id)
        )
    return found


async def _get(api: httpx.AsyncClient, path: str, **params: object) -> dict[str, Any]:
    response = await api.get(path, params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


@dataclass(frozen=True, slots=True)
class Figures:
    """One local day as the heatmap and the `active_minutes` series show it."""

    sessions: int
    minutes: float
    active_minutes: float


async def _figures(app: FastAPI, lifter: Lifter, day: date = DAY) -> Figures:
    async with signed_in(app, lifter.account) as api:
        heatmap = await _get(api, "/v1/stats/heatmap", year=day.year)
        series = await _get(
            api,
            "/v1/stats/series",
            metric="active_minutes",
            period="custom",
            **{"from": day.isoformat(), "to": day.isoformat()},
        )
    (entry,) = [d for d in heatmap["days"] if d["day"] == day.isoformat()]
    (point,) = series["points"]
    assert series["bucket"] == "day"
    assert point["start"] == day.isoformat()
    return Figures(entry["sessions"], entry["value"], point["value"])


async def test_a_linked_twin_counts_as_its_workout_and_one_outside_the_window_on_its_own(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Lifter, bob: Lifter
) -> None:
    """Alice: Strava first, a `WeightTraining` of 50 minutes at 10:05, then her Hevy workout from
    10:00 to 11:00, which links it: one session of 60 minutes. Bob: the same, but his
    `WeightTraining` starts at 10:25, outside the window: two sessions, 60 + 50 minutes."""
    twin = await _activity(sessionmaker, alice, T + timedelta(minutes=5), 50)
    hers = await _hevy(sessionmaker, alice, T, 60)
    await _activity(sessionmaker, bob, T + timedelta(minutes=25), 50)
    his = await _hevy(sessionmaker, bob, T, 60)
    assert (await _link(sessionmaker, hers), await _link(sessionmaker, his)) == (twin, None)

    assert await _figures(app, alice) == Figures(1, 60.0, 60.0)
    assert await _figures(app, bob) == Figures(2, 110.0, 110.0)


async def test_without_a_twin_nothing_changes(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Lifter, bob: Lifter
) -> None:
    """A run at 10:05 beside a Hevy workout is not its twin (not a strength sport): both count,
    for alice with a 30-minute run, for bob with a 40-minute ride and no workout."""
    await _activity(sessionmaker, alice, T + timedelta(minutes=5), 30, sport="Run")
    hers = await _hevy(sessionmaker, alice, T, 60)
    await _activity(sessionmaker, bob, T + timedelta(minutes=5), 40, sport="Ride")
    assert await _link(sessionmaker, hers) is None

    assert await _figures(app, alice) == Figures(2, 90.0, 90.0)
    assert await _figures(app, bob) == Figures(1, 40.0, 40.0)


async def test_an_activity_only_another_user_s_workout_names_still_counts(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Lifter, bob: Lifter
) -> None:
    """The match never links across users (ADR 0035); a stored value that names bob's activity
    from alice's workout must not take it out of bob's figures."""
    hers = await _hevy(sessionmaker, alice, T, 60)
    bobs = await _activity(sessionmaker, bob, T + timedelta(minutes=5), 50)
    async with sessionmaker.begin() as session:
        await session.execute(
            update(Workout).where(Workout.id == hers).values(strava_activity_id=bobs)
        )

    assert await _figures(app, alice) == Figures(1, 60.0, 60.0)
    assert await _figures(app, bob) == Figures(1, 50.0, 50.0)


async def test_an_app_workout_s_twin_is_left_out_too(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Lifter, bob: Lifter
) -> None:
    """A12: a link of any workout counts, as the demo seed links its app workouts. Bob logs an
    app workout from 18:00 to 19:15 linked to his `WeightTraining` of 70 minutes; alice has the
    same activity and an app workout that links nothing."""
    evening = T.replace(hour=18)
    for lifter, linked in ((alice, False), (bob, True)):
        strava_id = await _activity(sessionmaker, lifter, evening, 70)
        async with sessionmaker.begin() as session:
            session.add(
                Workout(
                    user_id=lifter.account.id,
                    client_id=uuid.uuid4(),
                    started_at=evening,
                    ended_at=evening + timedelta(minutes=75),
                    strava_activity_id=strava_id if linked else None,
                )
            )

    assert await _figures(app, alice) == Figures(2, 145.0, 145.0)
    assert await _figures(app, bob) == Figures(1, 75.0, 75.0)


async def test_a_twin_after_midnight_adds_no_active_day(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Lifter, bob: Lifter
) -> None:
    """A Hevy workout from 23:50 and its twin at 00:05 the next day: one session on the workout's
    day and none on the next, so the summary has one active day. Bob's workout is at 10:00, so
    his `WeightTraining` at 00:05 has no workout near it and makes the next day active too."""
    late = datetime(2026, 11, 2, 23, 50, tzinfo=UTC)
    next_day = DAY + timedelta(days=1)
    twin = await _activity(sessionmaker, alice, late + timedelta(minutes=15), 45)
    hers = await _hevy(sessionmaker, alice, late, 60)
    await _activity(sessionmaker, bob, late + timedelta(minutes=15), 45)
    his = await _hevy(sessionmaker, bob, T, 60)
    assert (await _link(sessionmaker, hers), await _link(sessionmaker, his)) == (twin, None)

    assert await _figures(app, alice) == Figures(1, 60.0, 60.0)
    assert await _figures(app, alice, next_day) == Figures(0, 0.0, 0.0)
    assert await _figures(app, bob, next_day) == Figures(1, 45.0, 45.0)
    window = {"period": "custom", "from": DAY.isoformat(), "to": next_day.isoformat()}
    for lifter, days in ((alice, 1), (bob, 2)):
        async with signed_in(app, lifter.account) as api:
            summary = await _get(api, "/v1/stats/summary", **window)
        assert summary["consistency"]["active_days"]["value"] == days


async def test_the_summary_counts_one_session_and_endurance_keeps_the_twin(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Lifter, bob: Lifter
) -> None:
    """Alice's linked twin: `strength.sessions` 1 and `consistency.active_days` 1. Both hold
    without the change too (A3): `strength` counts workouts only, and the twin falls on the
    workout's day; the heatmap, the series and the midnight test above carry the proof. The
    endurance block keeps the activity (A3): one activity in the group `other`. Bob: two Hevy
    workouts on two days and no activity."""
    twin = await _activity(sessionmaker, alice, T + timedelta(minutes=5), 50)
    hers = await _hevy(sessionmaker, alice, T, 60)
    await _hevy(sessionmaker, bob, T, 60)
    await _hevy(sessionmaker, bob, T + timedelta(days=1), 45)
    assert await _link(sessionmaker, hers) == twin

    window = {"period": "custom", "from": DAY.isoformat(), "to": (DAY + timedelta(1)).isoformat()}
    found = {}
    for name, lifter in (("alice", alice), ("bob", bob)):
        async with signed_in(app, lifter.account) as api:
            summary = await _get(api, "/v1/stats/summary", **window)
        found[name] = (
            summary["strength"]["sessions"]["value"],
            summary["consistency"]["active_days"]["value"],
            summary["endurance"]["totals"]["count"]["value"],
            [(g["group"], g["count"]["value"]) for g in summary["endurance"]["by_group"]],
        )
    assert found["alice"] == (1, 1, 1, [("other", 1)])
    assert found["bob"] == (2, 2, 0, [])


async def test_a_cached_year_shows_a_link_written_after_it(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis,
    alice: Lifter,
    bob: Lifter,
) -> None:
    """ADR 0038: Hevy first, then the twin is stored and the year is read and cached (two
    sessions); the match job links it, which moves alice's data version, so the next read is
    one session. Bob's year (his 45-minute workout linked to his twin), cached beside it, is
    read from the same key after alice's link."""
    hers = await _hevy(sessionmaker, alice, T, 60)
    twin = await _activity(sessionmaker, alice, T + timedelta(minutes=5), 50)
    await _activity(sessionmaker, bob, T + timedelta(minutes=5), 30)
    await _hevy(sessionmaker, bob, T, 45)
    assert await _link(sessionmaker, hers) is None

    assert await _figures(app, alice) == Figures(2, 110.0, 110.0)
    bob_before = await _figures(app, bob)
    assert bob_before == Figures(1, 45.0, 45.0)
    bob_keys = set(await redis.keys(f"stats:{bob.account.id}:*"))
    assert await redis.keys(f"stats:{alice.account.id}:*")  # the year is cached

    assert await match_activities(sessionmaker, alice.account.id, [twin], WINDOW) == 1
    assert await _link(sessionmaker, hers) == twin

    assert await _figures(app, alice) == Figures(1, 60.0, 60.0)
    assert await _figures(app, bob) == bob_before
    assert set(await redis.keys(f"stats:{bob.account.id}:*")) == bob_keys
