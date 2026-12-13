"""Which new Hevy workouts get a summary in Telegram, and its enqueue (P9.15 spec item 6, R5).

"New" is decided by the apply: `Applied.inserted` and `EventsApplied.inserted` name a workout whose
row the apply inserted. The webhook's processing queues the summary of such a workout; the
incremental sync only of one that ended less than `HEVY_SUMMARY_MAX_AGE_MINUTES` before the run,
so a workout logged late is history, not news. The first import and a re-projection never ask,
and an edit inserts nothing. `notify_hevy_workout` in `modules/notifications` sends it, queued by
name; its claim makes it once when both paths see one workout.
"""

from datetime import datetime, timedelta

from trainsync.core.jobs import JobQueue
from trainsync.core.logging import get_logger
from trainsync.modules.hevy.apply import NewWorkout

log = get_logger(__name__)

# The `path` of `hevy_summary_queued`.
WEBHOOK = "webhook"
SYNC = "sync"


def summary_due(workout: NewWorkout, run_started: datetime, max_age: timedelta) -> bool:
    """The incremental sync's rule: the workout ended less than `max_age` before the run."""
    return run_started - workout.ended_at < max_age


async def queue_summary(queue: JobQueue, user_id: int, workout: NewWorkout, path: str) -> None:
    """Queue `notify_hevy_workout` under its one job id; `summary_enqueued` is false while one is
    queued, running or its result kept."""
    enqueued = await queue.enqueue_hevy_summary(workout.workout_id)
    log.info(
        "hevy_summary_queued",
        user_id=user_id,
        workout_id=workout.workout_id,
        path=path,
        summary_enqueued=enqueued,
    )
