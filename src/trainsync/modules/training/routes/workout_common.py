"""Shared by the workout, set and program routes: the 404 lookup, the read-only check of an
imported workout, the best-effort coach event and the best-effort routine push."""

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.core.errors import error
from trainsync.core.jobs import CoachEvents, JobQueue
from trainsync.core.logging import get_logger
from trainsync.core.settings import Settings
from trainsync.modules.training.models import Workout, WorkoutSource
from trainsync.modules.training.repository import WorkoutRepository

log = get_logger(__name__)

NOT_FOUND = error("Unknown workout", "workout not found")
WORKOUT_ID_EXAMPLE = 42
# A Hevy workout is changed at Hevy, never here (P9.14, ADR 0040, "Read-only").
MANAGED_BY_HEVY_DETAIL = "managed_by_hevy"
MANAGED_BY_HEVY = error("The workout comes from Hevy and is changed there", MANAGED_BY_HEVY_DETAIL)


async def get_or_404(session: AsyncSession, user_id: int, workout_id: int) -> Workout:
    workout = await WorkoutRepository(session, user_id).get(workout_id)
    if workout is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "workout not found")
    return workout


async def get_writable_or_404(session: AsyncSession, user_id: int, workout_id: int) -> Workout:
    """The user's workout for a write: 404 when it is not theirs (ADR 0035), then 409
    `managed_by_hevy` when it was imported, with an `info` line `workout_write_refused`."""
    workout = await get_or_404(session, user_id, workout_id)
    if workout.source == WorkoutSource.HEVY:
        log.info(
            "workout_write_refused",
            user_id=user_id,
            workout_id=workout_id,
            status=status.HTTP_409_CONFLICT,
            outcome=MANAGED_BY_HEVY_DETAIL,
        )
        raise HTTPException(status.HTTP_409_CONFLICT, MANAGED_BY_HEVY_DETAIL)
    return workout


async def coach_event(events: CoachEvents, job: str, object_id: int) -> None:
    """Best effort (ADR 0030): a queue problem is logged, never fails the write it follows."""
    try:
        await events.coach_event(job, object_id)
    except Exception as exc:
        log.warning("coach_event_not_queued", job=job, object_id=object_id, error=str(exc))


async def queue_routine_push(queue: JobQueue, settings: Settings, user_id: int) -> None:
    """After a write that changes what the user's Hevy routines carry (an activation, a new
    version of the active program, a finished workout), queue the routine push by job name
    (P9.17 spec item 6; `training` never imports `hevy`, ADR 0033). Nothing while
    `HEVY_ENABLED` is false; whether the user's push is on is the job's to decide (A5). Best
    effort: a queue problem is logged with the error's type, never its text, and never fails
    the write it follows."""
    if not settings.hevy_enabled:
        return
    try:
        await queue.enqueue_hevy_push_routines(user_id)
    except Exception as exc:
        log.warning("hevy_push_not_queued", user_id=user_id, error=type(exc).__name__)
