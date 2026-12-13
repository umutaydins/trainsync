"""One session once (P9.15 spec item 7; ADR 0040, "One session once"): a Hevy workout links the
Strava strength activity that is the same gym session (`workouts.strava_activity_id`), and the
consistency statistics leave a linked activity out.

The rule (A10 of docs/log/P9.15-brief.md): a Hevy workout's twin is the user's nearest activity of
a strength sport type (`STRENGTH_SPORT_TYPES`), not soft-deleted, that starts at most the window
(`HEVY_STRAVA_MATCH_MINUTES`) before or after the workout and that no other workout links to; a
tie goes to the lower Strava id. Where several Hevy workouts of the user want one activity, the
nearest pair is linked first, so the nearer workout gets it and the other takes its next one or
none. Only Hevy workouts' links are written here; an app workout's link (the demo seed writes
them) is never changed, and its activity counts as taken.

Two writers keep the links, both under the user's connection held first (`lock_live`), then the
user's program rows `FOR KEY SHARE` (P9.17, A7) and then the workout rows (ADR 0040, "One user's
Hevy writers take turns"): the apply of a Hevy workout
relinks that workout last in its transaction (a new workout, an edited start, an activity deleted
meanwhile, all decided by one rule; a deleted workout takes its link with it), and the job
`hevy_match_activities`, which `sync` queues by name after it upserts a strength activity,
relinks the Hevy workouts near those activities or linked to them. A link is written only where
it differs, so the statistics' version (ADR 0038, a trigger on `workouts`) moves only with a
change, and `hevy_strava_linked` is logged only then. No unique index: every writer holds
`lock_live`.
"""

from collections.abc import Collection, Sequence
from datetime import datetime, timedelta

from sqlalchemy import Row, Select, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.logging import get_logger
from trainsync.modules.activities.models import STRENGTH_SPORT_TYPES, Activity
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.training.models import Workout, WorkoutSource
from trainsync.modules.training.repository import ProgramRepository, WorkoutRepository

log = get_logger(__name__)

# The default of `HEVY_STRAVA_MATCH_MINUTES`; the jobs pass the setting (`HevyDeps.strava_match`).
STRAVA_MATCH_WINDOW = timedelta(minutes=20)

# A held workout as stored now: its id, its start and its link.
_Held = Row[int, datetime, int | None]


async def nearest_activities(
    session: AsyncSession, user_id: int, workout_ids: Collection[int], window: timedelta
) -> dict[int, int | None]:
    """The Strava id each of these workouts of the user's links to by the rule, or `None`. Links
    held by these workouts count as free among them. Reads only."""
    return await _assign(session, user_id, await _workouts(session, user_id, workout_ids), window)


async def relink(
    session: AsyncSession, user_id: int, workout_ids: Collection[int], window: timedelta
) -> int:
    """Write the rule's link of each of these Hevy workouts of the user's, which the caller holds
    after `lock_live`, only where it differs. The links changed."""
    workouts = await _workouts(session, user_id, workout_ids)
    targets = await _assign(session, user_id, workouts, window)
    repository = WorkoutRepository(session, user_id)
    changed = 0
    for workout_id, _, previous in workouts:
        target = targets[workout_id]
        if await repository.link_strava_activity(workout_id, target):
            log.info(
                "hevy_strava_linked",
                user_id=user_id,
                workout_id=workout_id,
                strava_activity_id=target,
                previous=previous,
            )
            changed += 1
    return changed


async def match_activities(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    strava_activity_ids: Sequence[int],
    window: timedelta,
) -> int | None:
    """Relink the user's Hevy workouts that start within the window of one of these activities
    or link to one of them, in one transaction: the connection first, then the user's programs,
    then each workout row. The links changed; `None` when the user has no live Hevy connection
    (nothing is written)."""
    async with sessionmaker.begin() as session:
        if not await HevyConnectionRepository(session, user_id).lock_live():
            return None
        await ProgramRepository(session, user_id).hold_shared()  # before a workout row (A7)
        found = await session.scalars(_near(user_id, strava_activity_ids, window))
        workouts = WorkoutRepository(session, user_id)
        held = [workout_id for workout_id in found if await workouts.lock(workout_id) is not None]
        return await relink(session, user_id, held, window)


async def workout_for_activity(
    session: AsyncSession, user_id: int, strava_activity_id: int, window: timedelta
) -> int | None:
    """The Hevy workout of the user's that the match gives this activity, read as the job reads
    it now: the one linked to it, or the one the next match links to it. Reads only."""
    near = list(await session.scalars(_near(user_id, [strava_activity_id], window)))
    targets = await nearest_activities(session, user_id, near, window)
    return next((w for w, target in targets.items() if target == strava_activity_id), None)


def _near(user_id: int, strava_activity_ids: Sequence[int], window: timedelta) -> Select[int]:
    """The user's Hevy workouts within the window of one of these activities of the user's, or
    linked to one of them, by id."""
    within = exists().where(
        Activity.user_id == user_id,
        Activity.strava_activity_id.in_(strava_activity_ids),
        Activity.start_date.between(Workout.started_at - window, Workout.started_at + window),
    )
    return (
        select(Workout.id)
        .where(
            Workout.user_id == user_id,
            Workout.source == WorkoutSource.HEVY.value,
            or_(Workout.strava_activity_id.in_(strava_activity_ids), within),
        )
        .order_by(Workout.id)
    )


async def _workouts(
    session: AsyncSession, user_id: int, workout_ids: Collection[int]
) -> list[_Held]:
    """Id, start and link of these workouts of the user's, as stored now, by id."""
    if not workout_ids:
        return []
    rows = await session.execute(
        select(Workout.id, Workout.started_at, Workout.strava_activity_id)
        .where(Workout.user_id == user_id, Workout.id.in_(workout_ids))
        .order_by(Workout.id)
    )
    return list(rows.all())


async def _assign(
    session: AsyncSession,
    user_id: int,
    workouts: Sequence[_Held],
    window: timedelta,
) -> dict[int, int | None]:
    """The rule over these workouts: every (workout, activity) pair within the window, nearest
    first, then the lower Strava id; a pair is taken while neither of the two has one."""
    if not workouts:
        return {}
    ids = [workout_id for workout_id, _, _ in workouts]
    starts = [started_at for _, started_at, _ in workouts]
    linked_elsewhere = exists().where(
        Workout.user_id == user_id,
        Workout.strava_activity_id == Activity.strava_activity_id,
        Workout.id.not_in(ids),
    )
    activities = await session.execute(
        select(Activity.strava_activity_id, Activity.start_date).where(
            Activity.user_id == user_id,
            Activity.sport_type.in_(STRENGTH_SPORT_TYPES),
            Activity.deleted_at.is_(None),
            Activity.start_date.between(min(starts) - window, max(starts) + window),
            ~linked_elsewhere,
        )
    )
    candidates = list(activities)
    pairs = sorted(
        (abs(start_date - started_at), strava_id, workout_id)
        for workout_id, started_at, _ in workouts
        for strava_id, start_date in candidates
        if abs(start_date - started_at) <= window
    )
    targets: dict[int, int | None] = dict.fromkeys(ids)
    taken: set[int] = set()
    for _, strava_id, workout_id in pairs:
        if targets[workout_id] is None and strava_id not in taken:
            targets[workout_id] = strava_id
            taken.add(strava_id)
    return targets
