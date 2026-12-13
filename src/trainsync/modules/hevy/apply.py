"""Apply one Hevy workout event to the user's rows (P9.14; ADR 0040, "Raw plus projection",
"Workout import, in detail"): the raw copy, the workout and its sets, one transaction per workout.

Every writer of a Hevy workout takes its locks in one order: the user's connection first, held
exclusively (`lock_live`), so one user's Hevy writers take turns and a disconnect waits (A39);
then the user's program rows `FOR KEY SHARE` (`ProgramRepository.hold_shared`), so it takes turns
with a program edit that removes a day (P9.17, A7); the `workouts` row next (A7); what it reads of
the stored copy it reads while it holds them. A workout started from a routine of the user's
mapping gets that program day and the version the routine was pushed with, once (P9.17, spec
item 8). Last in its transaction the apply links the workout to its Strava strength twin, or drops
a link that no longer holds (P9.15, `match.relink`). Nothing here calls Hevy, queues a job or
sends a message: an imported history is not news (R6). `apply_updated` is public for P9.15's webhook
(A8), and it names the workout it inserted, whose summary the webhook and the incremental sync
queue (P9.15, R5); `apply_events` applies one read of the events feed, for the first import and
the incremental sync.
"""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.metrics import HEVY_SETS_SKIPPED, HEVY_WORKOUTS_APPLIED
from trainsync.integrations.hevy.models import UpdatedWorkoutEvent, Workout, WorkoutEvent
from trainsync.modules.hevy.link_repository import HevyExerciseLinkRepository
from trainsync.modules.hevy.match import STRAVA_MATCH_WINDOW, relink
from trainsync.modules.hevy.models import SkipReason
from trainsync.modules.hevy.projection import (
    TemplateLink,
    imported_workout,
    project,
    to_resolve,
    workout_client_id,
)
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.hevy.routine_repository import HevyRoutineRepository
from trainsync.modules.hevy.workout_repository import HevyWorkoutRepository, RawWorkout
from trainsync.modules.training.models import WorkoutSource
from trainsync.modules.training.repository import ProgramRepository, WorkoutRepository

# The events paths (the first import, the incremental sync, the webhook) queue the template sync
# for sets without a link this late, under its one job id: while it waits arq refuses that id, so
# they cause one template sync per user per quarter hour at most (A15 of P9.15, P9.14 QA finding
# 4). `PUT /v1/me/hevy` and the daily run queue it at once.
TEMPLATE_SYNC_DEFER = timedelta(minutes=15)


class AppliedEvent(StrEnum):
    """What an apply did: the `event` label of `hevy_workouts_applied_total`."""

    # An `updated` event that created or changed rows.
    UPDATED = "updated"
    # A `deleted` event that removed the workout.
    DELETED = "deleted"
    # Nothing changed: the same event again, or a `deleted` for a workout never seen.
    UNCHANGED = "unchanged"
    # Older than the stored copy: ignored.
    STALE = "stale"
    # A re-projection that changed rows.
    REPROJECTED = "reprojected"


@dataclass(frozen=True, slots=True)
class NewWorkout:
    """A Hevy workout an apply inserted: its `workouts` row and when it ended (P9.15, R5)."""

    workout_id: int
    ended_at: datetime


@dataclass(frozen=True, slots=True)
class Applied:
    """What one apply did. `event` is None when the user's connection is gone or being removed:
    nothing was written, and the caller stops."""

    event: AppliedEvent | None
    # The templates of the sets skipped as `no_link`: the events path queues the template sync
    # for them (A19).
    unlinked: frozenset[str] = frozenset()
    # The workout when this apply inserted its row; None for an edit, a copy seen before and a
    # re-projection. The webhook and the incremental sync queue its summary (P9.15).
    inserted: NewWorkout | None = None


@dataclass(frozen=True, slots=True)
class Written:
    """What one projection wrote."""

    changed: bool
    skipped: Mapping[SkipReason, int]
    unlinked: frozenset[str]


@dataclass(frozen=True, slots=True)
class EventsApplied:
    """What one read of the events feed did."""

    events: Counter[AppliedEvent]  # the applies, by what each did
    # The templates of the sets skipped as `no_link`, over every event: the caller queues the
    # template sync once for them (A19).
    unlinked: frozenset[str]
    # The workouts this read inserted and did not delete again, oldest event first: the
    # incremental sync queues their summaries (P9.15, R5); the first import does not look.
    inserted: tuple[NewWorkout, ...] = ()


NOT_LIVE = Applied(None)


async def apply_events(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    events: Sequence[WorkoutEvent],
    now: datetime,
    *,
    match_window: timedelta,
) -> EventsApplied | None:
    """Apply events as the feed gives them, newest first, in the opposite order: oldest first,
    so an edit and a later delete of one workout end deleted (A16). Each event in its own
    transaction. `None` when the connection is gone or being removed: the events after that one
    are not applied, and the caller stops."""
    counts: Counter[AppliedEvent] = Counter()
    unlinked: set[str] = set()
    inserted: dict[str, NewWorkout] = {}  # by Hevy's workout id
    for event in reversed(events):
        if isinstance(event, UpdatedWorkoutEvent):
            applied = await apply_updated(
                sessionmaker, user_id, event.workout, now, match_window=match_window
            )
        else:
            applied = await apply_deleted(sessionmaker, user_id, event.id, event.deleted_at)
        if applied.event is None:
            return None
        counts[applied.event] += 1
        unlinked |= applied.unlinked
        if isinstance(event, UpdatedWorkoutEvent):
            if applied.inserted is not None:
                inserted[event.workout.id] = applied.inserted
        elif applied.event is AppliedEvent.DELETED:
            inserted.pop(event.id, None)  # gone again: no summary of a workout that is not there
    return EventsApplied(counts, frozenset(unlinked), tuple(inserted.values()))


async def apply_updated(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    workout: Workout,
    now: datetime,
    *,
    match_window: timedelta = STRAVA_MATCH_WINDOW,
) -> Applied:
    """An `updated` event (or a workout P9.15's webhook fetched): the raw copy, the workout and
    exactly its projected sets, then its link to a Strava twin within `match_window`. An
    `updated_at` older than the stored copy's changes nothing; the same workout again writes
    nothing."""
    written: Written | None = None
    linked = False
    row = imported_workout(workout)
    async with sessionmaker.begin() as session:
        if not await HevyConnectionRepository(session, user_id).lock_live():
            return NOT_LIVE
        await ProgramRepository(session, user_id).hold_shared()  # before a workout row (A7)
        held, inserted = await WorkoutRepository(session, user_id).lock_imported(row)
        stored = await HevyWorkoutRepository(session, user_id).stored(workout.id)
        if stored is None or workout.updated_at >= stored.hevy_updated_at:
            written = await write_projection(session, user_id, held.id, workout, workout.raw(), now)
            # Last, with the start just written (P9.15, "One session once").
            linked = await relink(session, user_id, [held.id], match_window) > 0
    if written is None:
        return counted(Applied(AppliedEvent.STALE))
    projected = inserted or written.changed
    applied = Applied(
        AppliedEvent.UPDATED if projected or linked else AppliedEvent.UNCHANGED,
        written.unlinked,
        NewWorkout(held.id, row.ended_at) if inserted else None,
    )
    return counted(applied, written.skipped if projected else None)


async def apply_deleted(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    hevy_workout_id: str,
    deleted_at: datetime | None,
) -> Applied:
    """A `deleted` event: the workout goes, and by cascade its sets and its raw copy. A workout
    never seen changes nothing; a `deleted_at` older than the stored copy is ignored."""
    async with sessionmaker.begin() as session:
        if not await HevyConnectionRepository(session, user_id).lock_live():
            return NOT_LIVE
        await ProgramRepository(session, user_id).hold_shared()  # before a workout row (A7)
        raws = HevyWorkoutRepository(session, user_id)
        workouts = WorkoutRepository(session, user_id)
        found = await raws.stored(hevy_workout_id)
        # The workout row second (A7), and the stored copy read again while it is held.
        if found is not None and await workouts.lock(found.workout_id) is not None:
            found = await raws.stored(hevy_workout_id)
        else:
            found = None
        if found is None:
            event = AppliedEvent.UNCHANGED
        elif deleted_at is not None and deleted_at < found.hevy_updated_at:
            event = AppliedEvent.STALE
        elif await workouts.delete_imported(workout_client_id(hevy_workout_id), WorkoutSource.HEVY):
            event = AppliedEvent.DELETED
        else:  # pragma: no cover - the row is held, so it is there
            event = AppliedEvent.UNCHANGED
    return counted(Applied(event))


async def write_projection(
    session: AsyncSession,
    user_id: int,
    workout_id: int,
    workout: Workout,
    raw: Mapping[str, object],
    now: datetime,
) -> Written:
    """Project the workout through the user's links and write the result into the held
    `workouts` row, its sets and its raw copy, each only where a value differs. The exercises of
    `pending` links are made first, and only for templates with a set to store (A27). A workout
    started from a routine of the user's mapping gets its day and version (`link_day`)."""
    link_repository = HevyExerciseLinkRepository(session, user_id)
    links = await link_repository.projection_links(
        {exercise.exercise_template_id for exercise in workout.exercises}
    )
    pending = to_resolve(workout, links)
    if pending:
        made = await link_repository.resolve(sorted(pending), now)
        links = {
            **links,
            **{t: TemplateLink(links[t].hevy_type, made.get(t)) for t in pending},
        }
    projection = project(workout, links)
    workouts = WorkoutRepository(session, user_id)
    # Each write runs, whatever the one before it did.
    changed = await workouts.update_imported(workout_id, projection.workout)
    changed = await workouts.replace_imported_sets(workout_id, projection.sets) > 0 or changed
    stored = RawWorkout(
        hevy_workout_id=workout.id,
        workout_id=workout_id,
        raw=raw,
        hevy_updated_at=workout.updated_at,
        projected_sets=len(projection.sets),
        skipped=projection.skipped,
    )
    changed = await HevyWorkoutRepository(session, user_id).put(stored, now) or changed
    changed = await link_day(session, user_id, workout_id, workout.routine_id) or changed
    return Written(changed, projection.skipped, projection.unlinked)


async def link_day(
    session: AsyncSession, user_id: int, workout_id: int, routine_id: str | None
) -> bool:
    """The back-link (P9.17 spec item 8): a Hevy workout started from a routine the user's mapping
    holds is that routine's program day, under the version it was pushed with. Set once, while
    the workout has no day, and never moved by a later apply; a routine no longer mapped links
    nothing. `True` when the row changed."""
    if routine_id is None:
        return False
    found = await HevyRoutineRepository(session, user_id).day_of(routine_id)
    if found is None:
        return False
    workouts = WorkoutRepository(session, user_id)
    return await workouts.link_program_day(
        workout_id, found.program_day_id, found.program_version_id
    )


def counted(applied: Applied, skipped: Mapping[SkipReason, int] | None = None) -> Applied:
    """Count an apply once its transaction has ended, and the skipped sets of a projection that
    was written (R16: fixed label values only)."""
    if applied.event is not None:
        HEVY_WORKOUTS_APPLIED.labels(event=applied.event.value).inc()
    for reason, count in (skipped or {}).items():
        HEVY_SETS_SKIPPED.labels(reason=reason.value).inc(count)
    return applied
