"""`notify_hevy_workout`: the summary of a new Hevy workout in the user's chat, once (P9.15 spec
item 6; ADR 0040, ADR 0012).

Queued by name (`JobQueue.enqueue_hevy_summary`, job id `notify-hevy:{workout_id}`) by the Hevy
webhook's processing when its apply inserted the workout, and by the incremental sync when its
apply inserted it and it ended less than `HEVY_SUMMARY_MAX_AGE_MINUTES` before the run
(`modules/hevy/summary.py`); the first import, an edit and a re-projection never queue it.

Sent like the new-activity message (`tasks.claim_and_send`, A14): to the user's linked chat
whenever the bot is on, no quiet hours. The claim `(hevy_workout, workouts.id)` before the send
makes it once when both paths, a second enqueue or a second run meet; a definite failure releases
it and arq tries again with backoff, an unknown outcome keeps it. The text is what `/done` shows
(sets, exercises, volume, duration, records) under a header line, in the user's language and tone.
There is no program verdict, also for a workout started from a routine trainsync pushed, which has
its program day since P9.17 (`modules/hevy/apply.link_day`). No line holds the workout's title or
notes.
"""

from typing import Any

from arq.worker import func
from sqlalchemy import select

from trainsync.core.logging import job_log_context
from trainsync.integrations.notifier import NotifyFailedError
from trainsync.modules.chat.common import thousands
from trainsync.modules.chat.training import record_lines
from trainsync.modules.chat.units import duration
from trainsync.modules.coach.context import using_context
from trainsync.modules.coach.packs import Key
from trainsync.modules.notifications.models import NotificationKind
from trainsync.modules.notifications.recipients import recipient
from trainsync.modules.notifications.tasks import (
    NOTIFY_CTX_KEY,
    NOTIFY_MAX_TRIES,
    NotifyDeps,
    claim_and_send,
    count,
    retry_or_give_up,
)
from trainsync.modules.training.models import Workout, WorkoutSource
from trainsync.modules.training.workout_detail import workout_detail

# The prefix of this sender's outcomes in `notifications_total` (`hevy_sent`, ...).
HEVY = "hevy_"
KIND = NotificationKind.HEVY_WORKOUT


async def send_hevy_summary(deps: NotifyDeps, workout_id: int) -> str:
    """Outcome: sent / duplicate / skipped (gone, or not a Hevy workout) / disabled (the user
    linked no chat) / unknown. Raises `NotifyFailedError` after releasing the claim."""
    async with deps.sessionmaker() as session:
        user_id = await session.scalar(
            select(Workout.user_id).where(
                Workout.id == workout_id, Workout.source == WorkoutSource.HEVY.value
            )
        )
    if user_id is None:
        return count(deps, "skipped", HEVY)
    who = await recipient(deps.sessionmaker, deps.settings, user_id)
    if who is None:
        return count(deps, "disabled", HEVY)
    with using_context(who.context()):
        text = await summary_text(deps, who.user_id, workout_id)
    if text is None:
        return count(deps, "skipped", HEVY)  # deleted before we got here
    fields = {"workout_id": workout_id, "kind": KIND.value}
    return await claim_and_send(deps, who, KIND, workout_id, text, fields=fields, prefix=HEVY)


async def summary_text(deps: NotifyDeps, user_id: int, workout_id: int) -> str | None:
    """The header, the `/done` line and the records of the user's Hevy workout, decorated by the
    voice; None when it is gone. Called inside the user's `using_context`."""
    async with deps.sessionmaker() as session:
        workout = await session.get(Workout, workout_id)
        if workout is None or workout.user_id != user_id or workout.source != WorkoutSource.HEVY:
            return None
        detail = await workout_detail(session, user_id, workout, deps.rules)
    msg = deps.msg
    ended = detail.ended_at or detail.started_at
    lines = [
        msg(Key.HEVY_WORKOUT),
        msg(
            Key.DONE_SUMMARY,
            count=detail.set_count,
            exercises=detail.exercise_count,
            volume=thousands(detail.volume_kg),
            duration=duration(int((ended - detail.started_at).total_seconds())),
        ),
        *record_lines(detail.records, msg),
    ]
    text = "\n".join(lines)
    if deps.voice is not None:
        text = await deps.voice.decorate(text)
    return text


async def notify_hevy_workout(ctx: dict[str, Any], workout_id: int) -> str:
    with job_log_context(ctx, "notify_hevy_workout", workout_id=workout_id):
        deps: NotifyDeps = ctx[NOTIFY_CTX_KEY]
        job_try: int = ctx.get("job_try") or 1
        try:
            return await send_hevy_summary(deps, workout_id)
        except NotifyFailedError as exc:
            return retry_or_give_up(exc, job_try, {"workout_id": workout_id, "kind": KIND.value})


# The worker's `keep_result` (an hour), as `notify_new_activity`: a second enqueue within it is a
# no-op, and the claim covers the rest.
notify_hevy_workout_job = func(
    notify_hevy_workout, name="notify_hevy_workout", max_tries=NOTIFY_MAX_TRIES
)
