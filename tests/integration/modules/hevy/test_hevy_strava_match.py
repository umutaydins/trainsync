"""P9.15 spec item 7, ADR 0040 "One session once" (A10, A11, A23 of docs/log/P9.15-brief.md): a
Hevy workout links the user's nearest Strava strength activity (`WeightTraining`, `Workout`,
`Crossfit`, not soft-deleted) that starts within `HEVY_STRAVA_MATCH_MINUTES` of it and that no
other workout links to; a tie goes to the lower Strava id; of two Hevy workouts that want one
activity, the nearer gets it. The apply links when Strava came first; the job
`hevy_match_activities`, which `sync` queues by name after a strength upsert, links when Hevy came
first. An edit of the workout's start, or of the activity's at Strava, moves or drops the link; a
deleted workout takes its link with it; an app workout's link is never written; `update_imported`
leaves the column alone. Each writer takes the user's connection first (`lock_live`), then the
workout rows; a link written moves the user's statistics version (ADR 0038), an equal one writes
nothing. Two users never share a link (ADR 0035)."""

import itertools
import uuid
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import structlog
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import event, func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.support.accounts import Account
from tests.support.factories import create_athlete, strava_activity
from tests.support.hevy import NOW
from tests.support.hevy_connections import KEY_1, KEY_2, connect_hevy, queued
from tests.support.hevy_workouts import hevy_workout_json
from trainsync.core.crypto import TokenCipher
from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.models import Workout, WorkoutEventsPage
from trainsync.integrations.strava.models import StravaActivity
from trainsync.modules.activities.models import Activity
from trainsync.modules.hevy.access import HevyAccess
from trainsync.modules.hevy.apply import Applied, AppliedEvent, apply_deleted, apply_updated
from trainsync.modules.hevy.match import workout_for_activity
from trainsync.modules.hevy.models import HevyConnection, HevyWorkout
from trainsync.modules.hevy.tasks import (
    HEVY_CTX_KEY,
    HevyDeps,
    hevy_backfill,
    hevy_match_activities,
    hevy_sync,
)
from trainsync.modules.hevy.webhook import handle_webhook_event
from trainsync.modules.stats.models import UserDataVersion
from trainsync.modules.sync.context import CTX_KEY
from trainsync.modules.sync.webhook_repository import WebhookEventRepository
from trainsync.modules.sync.webhooks import process_webhook_event
from trainsync.modules.training.models import Workout as WorkoutRow
from trainsync.modules.training.models import WorkoutSource
from trainsync.modules.training.repository import ImportedWorkout, WorkoutRepository

W1, W2, W3 = (f"0d3c2b1a-0000-4000-8000-0000000000f{n}" for n in (1, 2, 3))
T = datetime(2026, 11, 2, 10, 0, tzinfo=UTC)  # a Hevy workout's start
WINDOW = timedelta(minutes=20)  # `HEVY_STRAVA_MATCH_MINUTES`' default
_strava_ids = itertools.count(910_001)


def _iso(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def _hevy(workout_id: str, start: datetime, *, saved: int = 0, title: str = "Push") -> Workout:
    """A Hevy workout of one hour from `start`; each edit is saved `saved` minutes later."""
    updated = T + timedelta(days=30, minutes=saved)
    return Workout.model_validate(
        hevy_workout_json(
            workout_id,
            title=title,
            start=_iso(start),
            end=_iso(start + timedelta(hours=1)),
            updated_at=_iso(updated),
        )
    )


async def _connected(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, user: Account, key: str
) -> int:
    """Connected to Hevy and to Strava (an athlete of the user's); the athlete's id."""
    await connect_hevy(sessionmaker, cipher, user.id, hevy_user_id=f"hevy-{user.id}", key=key)
    return await create_athlete(sessionmaker, 7000 + user.id, user_id=user.id)


async def _activity(
    sessionmaker: async_sessionmaker[AsyncSession],
    user: Account,
    athlete_id: int,
    start: datetime,
    *,
    sport: str = "WeightTraining",
    deleted: bool = False,
    strava_id: int | None = None,
) -> int:
    """A Strava activity of the user's as `sync` stores it; its Strava id."""
    strava_id = strava_id or next(_strava_ids)
    async with sessionmaker.begin() as session:
        session.add(
            Activity(
                user_id=user.id,
                strava_activity_id=strava_id,
                athlete_id=athlete_id,
                name=f"{sport} {strava_id}",
                sport_type=sport,
                start_date=start,
                distance_m=0.0,
                moving_time_s=3000,
                elapsed_time_s=3000,
                elevation_gain_m=0.0,
                average_heartrate=None,
                raw={"id": strava_id},
                deleted_at=NOW if deleted else None,
            )
        )
    return strava_id


async def _apply(
    sessionmaker: async_sessionmaker[AsyncSession],
    user: Account,
    workout: Workout,
    window: timedelta = WINDOW,
) -> Applied:
    return await apply_updated(sessionmaker, user.id, workout, NOW, match_window=window)


async def _link(
    sessionmaker: async_sessionmaker[AsyncSession], user: Account, hevy_workout_id: str
) -> int | None:
    """The Strava id the user's Hevy workout links to; fails when there is no such workout."""
    async with sessionmaker() as session:
        found = await session.execute(
            select(WorkoutRow.strava_activity_id)
            .join(HevyWorkout, HevyWorkout.workout_id == WorkoutRow.id)
            .where(HevyWorkout.user_id == user.id, HevyWorkout.hevy_workout_id == hevy_workout_id)
        )
        link: int | None = found.scalar_one()
    return link


async def _workout_id(
    sessionmaker: async_sessionmaker[AsyncSession], user: Account, hevy_workout_id: str
) -> int:
    async with sessionmaker() as session:
        found = await session.scalar(
            select(HevyWorkout.workout_id).where(
                HevyWorkout.user_id == user.id, HevyWorkout.hevy_workout_id == hevy_workout_id
            )
        )
    assert found is not None
    return found


async def _app_workout(
    sessionmaker: async_sessionmaker[AsyncSession],
    user: Account,
    start: datetime,
    strava_activity_id: int | None,
) -> int:
    """A workout logged in the app, linked as the demo seed links its workouts."""
    async with sessionmaker.begin() as session:
        row = WorkoutRow(
            user_id=user.id,
            client_id=uuid.uuid4(),
            started_at=start,
            ended_at=start + timedelta(hours=1),
            strava_activity_id=strava_activity_id,
        )
        session.add(row)
        await session.flush()
        return row.id


async def _app_link(sessionmaker: async_sessionmaker[AsyncSession], workout_id: int) -> int | None:
    async with sessionmaker() as session:
        row = await session.get(WorkoutRow, workout_id)
    assert row is not None
    assert row.source == WorkoutSource.APP
    return row.strava_activity_id


async def _version(sessionmaker: async_sessionmaker[AsyncSession], user: Account) -> int:
    async with sessionmaker() as session:
        found = await session.scalar(
            select(UserDataVersion.version).where(UserDataVersion.user_id == user.id)
        )
    return int(found or 0)


class _AnyQueue:
    """Takes every job and records nothing: these tests look at links only."""

    def __getattr__(self, name: str) -> Callable[..., Awaitable[bool]]:
        async def enqueue(*args: object, **kwargs: object) -> bool:
            return True

        return enqueue


@dataclass
class _Feed(HevyAccess):
    """Hevy as the three events paths read it: one page of `updated` events of these workouts,
    and each workout by id. Never a real call."""

    workouts: list[Workout] = field(default_factory=list)

    async def call[R](
        self, user_id: int, request: Callable[[HevyClient, SecretStr], Awaitable[R]]
    ) -> R:
        return await request(self, SecretStr("unused"))  # type: ignore[arg-type]

    async def workout_events(
        self, key: SecretStr, since: datetime, page: int = 1, **_: object
    ) -> WorkoutEventsPage:
        events = [{"type": "updated", "workout": w.raw()} for w in self.workouts]
        return WorkoutEventsPage.model_validate({"page": 1, "page_count": 1, "events": events})

    async def workout(self, key: SecretStr, workout_id: str, **_: object) -> Workout:
        (found,) = [w for w in self.workouts if w.id == workout_id]
        return found


def _deps(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    strava_match: timedelta = WINDOW,
    access: HevyAccess | None = None,
) -> HevyDeps:
    return HevyDeps(
        sessionmaker,
        access or _Feed(),
        lambda: NOW,
        _AnyQueue(),  # type: ignore[arg-type]
        True,
        strava_match=strava_match,
    )


async def _match(
    sessionmaker: async_sessionmaker[AsyncSession],
    user: Account,
    strava_ids: list[int],
    *,
    strava_match: timedelta = WINDOW,
) -> str:
    """The job, as the worker runs it with `HEVY_STRAVA_MATCH_MINUTES`."""
    ctx = {HEVY_CTX_KEY: _deps(sessionmaker, strava_match=strava_match), "job_id": "match"}
    return await hevy_match_activities(ctx, user.id, strava_ids)


# ---------------------------------------------------------------- the rule


async def test_the_nearest_strength_activity_within_the_window_is_linked(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    """Strava first: the apply links the nearest one, whatever the order of the Strava ids."""
    athlete = await _connected(sessionmaker, cipher, alice, KEY_1)
    await _activity(sessionmaker, alice, athlete, T + timedelta(minutes=5))
    nearer = await _activity(sessionmaker, alice, athlete, T - timedelta(minutes=3))

    applied = await _apply(sessionmaker, alice, _hevy(W1, T))

    assert applied.event is AppliedEvent.UPDATED
    assert await _link(sessionmaker, alice, W1) == nearer


async def test_a_tie_goes_to_the_lower_strava_id(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    athlete = await _connected(sessionmaker, cipher, alice, KEY_1)
    await _activity(sessionmaker, alice, athlete, T - timedelta(minutes=5), strava_id=920_002)
    await _activity(sessionmaker, alice, athlete, T + timedelta(minutes=5), strava_id=920_001)

    await _apply(sessionmaker, alice, _hevy(W1, T))

    assert await _link(sessionmaker, alice, W1) == 920_001


@pytest.mark.parametrize(
    ("window", "offset", "linked"),
    [
        (WINDOW, -WINDOW, True),
        (WINDOW, WINDOW, True),
        (WINDOW, -WINDOW - timedelta(seconds=1), False),
        (WINDOW, WINDOW + timedelta(seconds=1), False),
        (timedelta(minutes=30), timedelta(minutes=30), True),
    ],
    ids=["20 before", "20 after", "20 and a second before", "20 and a second after", "30 of 30"],
)
async def test_the_window_holds_both_of_its_edges(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    window: timedelta,
    offset: timedelta,
    linked: bool,
) -> None:
    athlete = await _connected(sessionmaker, cipher, alice, KEY_1)
    activity = await _activity(sessionmaker, alice, athlete, T + offset)

    await _apply(sessionmaker, alice, _hevy(W1, T), window)

    assert await _link(sessionmaker, alice, W1) == (activity if linked else None)


async def test_in_one_read_each_workout_keeps_to_its_own_window(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    """The job reads one activity for two workouts 30 minutes apart: the first takes it, and an
    activity 19 minutes before the first lies in that read but 49 minutes from the second, which
    stays alone."""
    athlete = await _connected(sessionmaker, cipher, alice, KEY_1)
    await _apply(sessionmaker, alice, _hevy(W1, T + timedelta(minutes=15)))
    await _apply(sessionmaker, alice, _hevy(W2, T + timedelta(minutes=45)))
    await _activity(sessionmaker, alice, athlete, T - timedelta(minutes=4))
    between = await _activity(sessionmaker, alice, athlete, T + timedelta(minutes=30))

    assert await _match(sessionmaker, alice, [between]) == "matched"

    assert (await _link(sessionmaker, alice, W1), await _link(sessionmaker, alice, W2)) == (
        between,
        None,
    )


@pytest.mark.parametrize("case", ["run", "deleted", "an app workout's", "a hevy workout's"])
async def test_a_run_a_deleted_or_a_taken_activity_is_not_linked(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    case: str,
) -> None:
    athlete = await _connected(sessionmaker, cipher, alice, KEY_1)
    near = T + timedelta(minutes=5)
    if case == "run":
        await _activity(sessionmaker, alice, athlete, near, sport="Run")
    elif case == "deleted":
        await _activity(sessionmaker, alice, athlete, near, deleted=True)
    elif case == "an app workout's":
        taken = await _activity(sessionmaker, alice, athlete, near)
        await _app_workout(sessionmaker, alice, near, taken)
    else:  # another Hevy workout's, nearer to it
        taken = await _activity(sessionmaker, alice, athlete, near)
        await _apply(sessionmaker, alice, _hevy(W2, near))
        assert await _link(sessionmaker, alice, W2) == taken

    await _apply(sessionmaker, alice, _hevy(W1, T))

    assert await _link(sessionmaker, alice, W1) is None


@pytest.mark.parametrize("order", ["strava second", "the farther linked first"])
async def test_of_two_hevy_workouts_the_nearer_gets_the_activity(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    order: str,
) -> None:
    """Two Hevy workouts 12 minutes apart and an activity 10 minutes after the first: the job
    gives it to the second, also when the first took it on its apply before the second came."""
    athlete = await _connected(sessionmaker, cipher, alice, KEY_1)
    at = T + timedelta(minutes=10)
    first = None if order == "strava second" else await _activity(sessionmaker, alice, athlete, at)
    await _apply(sessionmaker, alice, _hevy(W1, T))
    await _apply(sessionmaker, alice, _hevy(W2, T + timedelta(minutes=12)))
    assert (await _link(sessionmaker, alice, W1), await _link(sessionmaker, alice, W2)) == (
        first,
        None,
    )
    activity = first or await _activity(sessionmaker, alice, athlete, at)

    assert await _match(sessionmaker, alice, [activity]) == "matched"

    assert (await _link(sessionmaker, alice, W1), await _link(sessionmaker, alice, W2)) == (
        None,
        activity,
    )


# ---------------------------------------------------------------- who links, and when


async def test_strava_first_the_apply_links_and_hevy_first_the_job_links(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    athlete = await _connected(sessionmaker, cipher, alice, KEY_1)
    first = await _activity(sessionmaker, alice, athlete, T + timedelta(minutes=5))
    await _apply(sessionmaker, alice, _hevy(W1, T))
    assert await _link(sessionmaker, alice, W1) == first

    later = T + timedelta(days=1)
    await _apply(sessionmaker, alice, _hevy(W2, later))
    assert await _link(sessionmaker, alice, W2) is None
    second = await _activity(sessionmaker, alice, athlete, later + timedelta(minutes=5))

    assert await _match(sessionmaker, alice, [second]) == "matched"
    assert await _link(sessionmaker, alice, W2) == second


class _Activities:
    """Strava's answer for each activity id the webhook asks for."""

    def __init__(self, *activities: StravaActivity) -> None:
        self.by_id = {a.id: a for a in activities}

    async def get_activity(self, athlete_id: int, activity_id: int, **_: object) -> StravaActivity:
        return self.by_id[activity_id]


@dataclass
class _Worker:
    """The parts of `WorkerContext` that `process_webhook_event` reads."""

    sessionmaker: async_sessionmaker[AsyncSession]
    strava: _Activities
    redis: Any
    webhook_handlers: Mapping[str, Any] = field(default_factory=dict)

    def clock(self) -> datetime:
        return NOW


async def test_a_strength_upsert_queues_the_match_by_name_and_a_run_none(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    """Hevy first, end to end: Strava's webhook for a `WeightTraining` (a create, then an update)
    queues `hevy_match_activities` by name with the user and the activity's id, after the
    upsert's commit; a `Run` queues none. The queued job links the workout."""
    await connect_hevy(sessionmaker, cipher, alice.id, hevy_user_id="hevy-a", key=KEY_1)
    await create_athlete(sessionmaker, 8001, user_id=alice.id)
    await _apply(sessionmaker, alice, _hevy(W1, T))
    lift = strava_activity(
        930_001, sport_type="WeightTraining", start_date=_iso(T + timedelta(minutes=4))
    )
    run = strava_activity(930_002, sport_type="Run", start_date=_iso(T + timedelta(minutes=2)))
    pool = app.state.job_queue.pool
    worker = _Worker(sessionmaker, _Activities(lift, run), pool)

    for activity_id, aspect in ((lift.id, "create"), (lift.id, "update"), (run.id, "create")):
        async with sessionmaker.begin() as session:
            event_id = await WebhookEventRepository(session).insert_new(
                f"{activity_id}:{aspect}",
                {
                    "object_type": "activity",
                    "aspect_type": aspect,
                    "object_id": activity_id,
                    "owner_id": 8001,
                },
            )
        assert event_id is not None
        assert await process_webhook_event({CTX_KEY: worker}, event_id) == "upserted"

    matches = [(f, args) for f, args, _ in await queued(app) if f == "hevy_match_activities"]
    assert matches == [("hevy_match_activities", (alice.id, [lift.id]))] * 2
    assert await _link(sessionmaker, alice, W1) is None
    assert await _match(sessionmaker, alice, [lift.id]) == "matched"
    assert await _link(sessionmaker, alice, W1) == lift.id


@pytest.mark.parametrize("path", ["webhook", "sync", "backfill", "job"])
async def test_each_path_matches_with_the_setting(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    path: str,
) -> None:
    """`HEVY_STRAVA_MATCH_MINUTES` at 30 (`HevyDeps.strava_match`), an activity 25 minutes from
    the workout: each path that links uses the setting, not the default of 20."""
    athlete = await _connected(sessionmaker, cipher, alice, KEY_1)
    activity = await _activity(sessionmaker, alice, athlete, T + timedelta(minutes=25))
    feed = _Feed([_hevy(W1, T)])
    deps = _deps(sessionmaker, strava_match=timedelta(minutes=30), access=feed)
    ctx = {HEVY_CTX_KEY: deps, "job_id": path}

    if path == "webhook":
        payload = {"user_id": alice.id, "workout_id": W1}
        assert await handle_webhook_event(deps, payload, NOW) == ("applied", None)
    elif path == "sync":
        async with sessionmaker.begin() as session:
            await session.execute(
                update(HevyConnection)
                .where(HevyConnection.user_id == alice.id)
                .values(backfill_started_at=NOW, backfill_finished_at=NOW, events_since=NOW)
            )
        assert await hevy_sync(ctx, alice.id) == "synced"
    elif path == "backfill":
        assert await hevy_backfill(ctx, alice.id) == "finished"
    else:
        await _apply(sessionmaker, alice, _hevy(W1, T))
        assert await _link(sessionmaker, alice, W1) is None
        assert await hevy_match_activities(ctx, alice.id, [activity]) == "matched"

    assert await _link(sessionmaker, alice, W1) == activity


# ---------------------------------------------------------------- changes


async def test_an_edit_of_either_start_moves_or_drops_the_link(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    """The workout's start edited at Hevy moves the link to the activity near the new start, then
    drops it; an activity's start edited at Strava (an upsert, then the job) drops it too."""
    athlete = await _connected(sessionmaker, cipher, alice, KEY_1)
    morning = await _activity(sessionmaker, alice, athlete, T + timedelta(minutes=5))
    later = T + timedelta(hours=4)
    afternoon = await _activity(sessionmaker, alice, athlete, later + timedelta(minutes=5))
    await _apply(sessionmaker, alice, _hevy(W1, T))
    assert await _link(sessionmaker, alice, W1) == morning

    moved = await _apply(sessionmaker, alice, _hevy(W1, later, saved=1))
    assert (moved.event, await _link(sessionmaker, alice, W1)) == (AppliedEvent.UPDATED, afternoon)
    with structlog.testing.capture_logs() as entries:
        await _apply(sessionmaker, alice, _hevy(W1, T + timedelta(hours=8), saved=2))
    assert await _link(sessionmaker, alice, W1) is None
    assert [e for e in entries if e["event"] == "hevy_strava_linked"] == [
        {
            "event": "hevy_strava_linked",
            "log_level": "info",
            "user_id": alice.id,
            "workout_id": await _workout_id(sessionmaker, alice, W1),
            "strava_activity_id": None,
            "previous": afternoon,
        }
    ]

    day = T + timedelta(days=1)
    twin = await _activity(sessionmaker, alice, athlete, day + timedelta(minutes=5))
    await _apply(sessionmaker, alice, _hevy(W2, day))
    assert await _link(sessionmaker, alice, W2) == twin
    async with sessionmaker.begin() as session:
        await session.execute(
            update(Activity)
            .where(Activity.strava_activity_id == twin)
            .values(start_date=day + timedelta(hours=3))
        )
    assert await _match(sessionmaker, alice, [twin]) == "matched"
    assert await _link(sessionmaker, alice, W2) is None


async def test_a_deleted_hevy_workout_takes_its_link_with_it(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    """The activity counts again, and the next Hevy workout near it can take it."""
    athlete = await _connected(sessionmaker, cipher, alice, KEY_1)
    activity = await _activity(sessionmaker, alice, athlete, T + timedelta(minutes=5))
    await _apply(sessionmaker, alice, _hevy(W1, T))
    assert await _link(sessionmaker, alice, W1) == activity

    await apply_deleted(sessionmaker, alice.id, W1, None)

    async with sessionmaker() as session:
        links = await session.scalar(
            select(func.count())
            .select_from(WorkoutRow)
            .where(WorkoutRow.strava_activity_id == activity)
        )
    assert links == 0
    await _apply(sessionmaker, alice, _hevy(W2, T + timedelta(minutes=2)))
    assert await _link(sessionmaker, alice, W2) == activity


async def test_an_app_workout_s_link_is_never_written(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    """Two workouts logged in the app: one linked to its twin as the demo seed links them, one
    without a link, each with a strength activity a few minutes off. The job reads all three
    activities and writes neither app workout."""
    athlete = await _connected(sessionmaker, cipher, alice, KEY_1)
    twin = await _activity(sessionmaker, alice, athlete, T)
    linked = await _app_workout(sessionmaker, alice, T, twin)
    near_linked = await _activity(sessionmaker, alice, athlete, T + timedelta(minutes=3))
    later = T + timedelta(hours=3)
    unlinked = await _app_workout(sessionmaker, alice, later, None)
    near_unlinked = await _activity(sessionmaker, alice, athlete, later + timedelta(minutes=5))

    assert await _match(sessionmaker, alice, [twin, near_linked, near_unlinked]) == "matched"

    assert (await _app_link(sessionmaker, linked), await _app_link(sessionmaker, unlinked)) == (
        twin,
        None,
    )


async def test_update_imported_leaves_the_link_alone(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    """R7: the import's write of a workout row never touches `strava_activity_id`. Shown on the
    repository itself: through the apply the relink, which comes after it, would write the link
    again and hide a write that dropped it. An edited title through the apply keeps it too."""
    athlete = await _connected(sessionmaker, cipher, alice, KEY_1)
    activity = await _activity(sessionmaker, alice, athlete, T + timedelta(minutes=5))
    await _apply(sessionmaker, alice, _hevy(W1, T))
    workout_id = await _workout_id(sessionmaker, alice, W1)

    async with sessionmaker.begin() as session:
        changed = await WorkoutRepository(session, alice.id).update_imported(
            workout_id,
            ImportedWorkout(
                client_id=uuid.uuid4(),
                started_at=T,
                ended_at=T + timedelta(hours=1),
                notes="Edited",
                source=WorkoutSource.HEVY,
            ),
        )
    assert changed
    assert await _link(sessionmaker, alice, W1) == activity
    await _apply(sessionmaker, alice, _hevy(W1, T, saved=1, title="Renamed"))
    assert await _link(sessionmaker, alice, W1) == activity


async def test_each_user_links_only_their_own_activities(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    """ADR 0035: alice and bob save one Hevy workout id at the same minute; bob's activity is
    nearer to alice's workout than her own. Each links their own, and a job of alice's that names
    bob's activity changes nothing."""
    alice_athlete = await _connected(sessionmaker, cipher, alice, KEY_1)
    bob_athlete = await _connected(sessionmaker, cipher, bob, KEY_2)
    alice_s = await _activity(sessionmaker, alice, alice_athlete, T + timedelta(minutes=10))
    bob_s = await _activity(sessionmaker, bob, bob_athlete, T + timedelta(minutes=2))

    await _apply(sessionmaker, alice, _hevy(W1, T))
    await _apply(sessionmaker, bob, _hevy(W1, T))
    assert await _match(sessionmaker, alice, [bob_s]) == "matched"
    assert await _match(sessionmaker, bob, [alice_s]) == "matched"

    assert (await _link(sessionmaker, alice, W1), await _link(sessionmaker, bob, W1)) == (
        alice_s,
        bob_s,
    )


async def test_a_user_without_hevy_is_skipped(
    sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    """A Strava user who never connected Hevy: the job takes nothing and writes nothing."""
    assert await _match(sessionmaker, alice, [910_000]) == "skipped"


# ---------------------------------------------------------------- locks, versions, lines


@contextmanager
def _statements(engine: AsyncEngine) -> Iterator[list[str]]:
    seen: list[str] = []

    def record(*args: Any) -> None:
        seen.append(args[2])  # (connection, cursor, statement, parameters, context, many)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


def _first(seen: list[str], *parts: str) -> int:
    """The first statement with every part; past the end when there is none."""
    return next(
        (i for i, statement in enumerate(seen) if all(p in statement for p in parts)), len(seen)
    )


async def test_the_job_holds_the_connection_then_each_workout_then_writes(
    engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    """ADR 0040, "One user's Hevy writers take turns" (A23): one transaction, the user's
    connection `FOR NO KEY UPDATE` first, then each workout row `FOR UPDATE`, then the link."""
    athlete = await _connected(sessionmaker, cipher, alice, KEY_1)
    await _apply(sessionmaker, alice, _hevy(W1, T))
    await _apply(sessionmaker, alice, _hevy(W2, T + timedelta(minutes=8)))
    activity = await _activity(sessionmaker, alice, athlete, T + timedelta(minutes=5))

    with _statements(engine) as seen:
        assert await _match(sessionmaker, alice, [activity]) == "matched"

    connection = _first(seen, "FROM hevy_connections", "FOR NO KEY UPDATE")
    workout = _first(seen, "FROM workouts", "FOR UPDATE")
    written = _first(seen, "UPDATE workouts SET strava_activity_id")
    assert connection < workout < written < len(seen)
    assert len([s for s in seen if "FROM workouts" in s and "FOR UPDATE" in s]) == 2
    assert await _link(sessionmaker, alice, W2) == activity


async def test_the_version_and_the_line_move_only_with_a_change(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    """ADR 0038: the link is an `UPDATE` of `workouts`, so the user's statistics version moves in
    its transaction; a second run finds the link in place, writes nothing and logs nothing."""
    athlete = await _connected(sessionmaker, cipher, alice, KEY_1)
    await _apply(sessionmaker, alice, _hevy(W1, T))
    activity = await _activity(sessionmaker, alice, athlete, T + timedelta(minutes=5))
    before = await _version(sessionmaker, alice)

    with structlog.testing.capture_logs() as entries:
        assert await _match(sessionmaker, alice, [activity]) == "matched"
    linked = await _version(sessionmaker, alice)
    with structlog.testing.capture_logs() as again:
        assert await _match(sessionmaker, alice, [activity]) == "matched"

    assert linked > before
    assert await _version(sessionmaker, alice) == linked
    assert [e for e in entries if e["event"] == "hevy_strava_linked"] == [
        {
            "event": "hevy_strava_linked",
            "log_level": "info",
            "user_id": alice.id,
            "workout_id": await _workout_id(sessionmaker, alice, W1),
            "strava_activity_id": activity,
            "previous": None,
        }
    ]
    assert [e for e in again if e["event"] == "hevy_strava_linked"] == []


# ---------------------------------------------------------------- for the new-activity message


async def test_workout_for_activity_names_the_linked_or_the_matching_workout(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    """Part 5's read (Q13): the Hevy workout an activity is linked to, or the one the job would
    link to it now; none for an activity without one, for a second activity near a workout that
    has its twin, or for another user's."""
    athlete = await _connected(sessionmaker, cipher, alice, KEY_1)
    bob_athlete = await _connected(sessionmaker, cipher, bob, KEY_2)
    linked = await _activity(sessionmaker, alice, athlete, T + timedelta(minutes=5))
    await _apply(sessionmaker, alice, _hevy(W1, T))
    second = await _activity(sessionmaker, alice, athlete, T + timedelta(minutes=6))
    day = T + timedelta(days=1)
    await _apply(sessionmaker, alice, _hevy(W2, day))
    pending = await _activity(sessionmaker, alice, athlete, day + timedelta(minutes=5))
    alone = await _activity(sessionmaker, alice, athlete, T + timedelta(days=2))
    bob_s = await _activity(sessionmaker, bob, bob_athlete, T + timedelta(minutes=5))

    async with sessionmaker() as session:
        found = [
            await workout_for_activity(session, alice.id, strava_id, WINDOW)
            for strava_id in (linked, pending, alone, second, bob_s)
        ]

    assert found == [
        await _workout_id(sessionmaker, alice, W1),
        await _workout_id(sessionmaker, alice, W2),
        None,
        None,
        None,
    ]
    assert await _link(sessionmaker, alice, W2) is None  # read only
