"""Enqueueing background jobs (arq). Job ids make repeated enqueues no-ops."""

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Protocol

from arq.connections import ArqRedis, RedisSettings

from trainsync.core.settings import Settings


class JobQueue(Protocol):
    async def enqueue_backfill(self, athlete_id: int) -> bool: ...

    async def enqueue_webhook_event(self, event_id: int) -> bool: ...

    async def enqueue_strava_disconnect(self, athlete_id: int) -> bool: ...

    async def enqueue_purge_user(self, user_id: int) -> bool: ...

    async def enqueue_hevy_backfill(self, user_id: int) -> bool: ...

    async def enqueue_hevy_disconnect(self, user_id: int) -> bool: ...

    async def enqueue_hevy_sync_templates(
        self, user_id: int, *, defer: timedelta | None = None
    ) -> bool: ...

    async def enqueue_hevy_reproject(
        self, user_id: int, template_id: str | None, changed_at: datetime
    ) -> bool: ...

    async def enqueue_hevy_sync(self, user_id: int) -> bool: ...

    async def enqueue_hevy_summary(self, workout_id: int) -> bool: ...

    async def enqueue_hevy_sync_body(self, user_id: int) -> bool: ...

    async def enqueue_hevy_push_routines(self, user_id: int) -> bool: ...

    async def enqueue_program_review(self, user_id: int, review_date: date) -> bool: ...

    async def enqueue_nutrition_review(self, user_id: int, review_date: date) -> bool: ...

    async def enqueue_health_import_read(self, import_id: int) -> bool: ...


class CoachEvents(Protocol):
    """Workout events the worker's coach reacts to (P6.11, ADR 0030)."""

    async def coach_event(self, job: str, object_id: int) -> None: ...


COACH_EVENT_JOBS = frozenset(
    {"coach_workout_started", "coach_set_logged", "coach_workout_finished"}
)


def backfill_job_id(athlete_id: int) -> str:
    return f"backfill:{athlete_id}"


def webhook_job_id(event_id: int) -> str:
    return f"webhook:{event_id}"


def notify_job_id(strava_activity_id: int) -> str:
    return f"notify:{strava_activity_id}"


def hevy_backfill_job_id(user_id: int) -> str:
    return f"hevy-backfill:{user_id}"  # the id P9.14 item 4 names


def hevy_disconnect_job_id(user_id: int) -> str:
    return f"hevy-disconnect:{user_id}"


def hevy_templates_job_id(user_id: int) -> str:
    return f"hevy-templates:{user_id}"  # one id for the sync at connect and the daily run


def hevy_sync_job_id(user_id: int) -> str:
    return f"hevy-sync:{user_id}"  # one id for the cron and the webhook (P9.15)


def hevy_body_job_id(user_id: int) -> str:
    return f"hevy-body:{user_id}"  # one id for the read at connect and the daily run (P9.16)


def hevy_push_job_id(user_id: int) -> str:
    """One id for every trigger of the routine push and the daily run (P9.17): many triggers
    while one push is queued or waits make that one push."""
    return f"hevy-push:{user_id}"


def hevy_reproject_job_id(user_id: int, template_id: str | None, changed_at: datetime) -> str:
    """One id per change: arq refuses an id while that job is queued or running, so a fixed id
    would drop a change made while the re-projection of the one before runs."""
    stamp = changed_at.astimezone(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    return f"hevy-reproject:{user_id}:{template_id or '*'}:{stamp}"


def hevy_summary_job_id(workout_id: int) -> str:
    """One id for the webhook and the incremental sync (P9.15); the claim in `notifications`
    makes the message once, this id only spares a second job."""
    return f"notify-hevy:{workout_id}"


def program_review_job_id(user_id: int) -> str:
    return f"proposals-review:{user_id}"


def health_import_job_id(import_id: int) -> str:
    """The read of an import's file (P9.3): queued again by a piece sent again, and by the sweep;
    its result is not kept, so the id is free again once a run ended."""
    return f"health_import:{import_id}"


def nutrition_review_job_id(user_id: int) -> str:
    return f"nutrition-review:{user_id}"


async def enqueue_new_activity_notification(pool: ArqRedis, strava_activity_id: int) -> bool:
    """`False` when this activity's notification job is already queued (or recently done)."""
    job = await pool.enqueue_job(
        "notify_new_activity", strava_activity_id, _job_id=notify_job_id(strava_activity_id)
    )
    return job is not None


async def enqueue_hevy_activity_match(
    pool: ArqRedis, user_id: int, strava_activity_ids: Sequence[int]
) -> bool:
    """Link the user's Hevy workouts to these Strava strength activities, just upserted (P9.15,
    ADR 0040, "One session once"). No fixed job id: each upsert's job must run after its own
    commit, and a run that finds the links in place writes nothing."""
    job = await pool.enqueue_job("hevy_match_activities", user_id, list(strava_activity_ids))
    return job is not None


class ArqJobQueue:
    def __init__(self, pool: ArqRedis) -> None:
        self.pool = pool

    async def enqueue_backfill(self, athlete_id: int) -> bool:
        """`False` when a backfill job for this athlete is already queued or running."""
        job = await self.pool.enqueue_job(
            "backfill", athlete_id, _job_id=backfill_job_id(athlete_id)
        )
        return job is not None

    async def enqueue_webhook_event(self, event_id: int) -> bool:
        """`False` when a job for this event is already queued or running."""
        job = await self.pool.enqueue_job(
            "process_webhook_event", event_id, _job_id=webhook_job_id(event_id)
        )
        return job is not None

    async def enqueue_strava_disconnect(self, athlete_id: int) -> bool:
        """Deauthorize at Strava, then drop the athlete's tokens and activities (ADR 0037)."""
        job = await self.pool.enqueue_job(
            "strava_disconnect", athlete_id, _job_id=f"strava_disconnect:{athlete_id}"
        )
        return job is not None

    async def enqueue_purge_user(self, user_id: int) -> bool:
        """Delete everything of a soft-deleted account (ADR 0037)."""
        job = await self.pool.enqueue_job("purge_user", user_id, _job_id=f"purge_user:{user_id}")
        return job is not None

    async def enqueue_hevy_backfill(self, user_id: int) -> bool:
        """The first Hevy import (P9.14). `False` when one is already queued or running (or
        recently done)."""
        job = await self.pool.enqueue_job(
            "hevy_backfill", user_id, _job_id=hevy_backfill_job_id(user_id)
        )
        return job is not None

    async def enqueue_hevy_disconnect(self, user_id: int) -> bool:
        """Delete the user's Hevy rows and the connection (ADR 0040, "Leaving"). `False` when
        one is already queued or running."""
        job = await self.pool.enqueue_job(
            "hevy_disconnect", user_id, _job_id=hevy_disconnect_job_id(user_id)
        )
        return job is not None

    async def enqueue_hevy_sync_templates(
        self, user_id: int, *, defer: timedelta | None = None
    ) -> bool:
        """Link the user's Hevy exercise templates (P9.13). `False` while one is queued, waiting
        or running. The events paths pass `defer` (P9.15): arq refuses the id while the job
        waits, so they cause one template sync per user per `defer` at most."""
        job = await self.pool.enqueue_job(
            "hevy_sync_templates", user_id, _job_id=hevy_templates_job_id(user_id), _defer_by=defer
        )
        return job is not None

    async def enqueue_hevy_reproject(
        self, user_id: int, template_id: str | None, changed_at: datetime
    ) -> bool:
        """Rebuild the user's Hevy workouts with this template (all of them with `None`) from
        what Hevy sent (P9.14), after a change at `changed_at`."""
        job = await self.pool.enqueue_job(
            "hevy_reproject",
            user_id,
            template_id,
            _job_id=hevy_reproject_job_id(user_id, template_id, changed_at),
        )
        return job is not None

    async def enqueue_hevy_sync(self, user_id: int) -> bool:
        """The user's incremental Hevy sync (P9.14), for the cron and P9.15's webhook. `False`
        while one is queued or running."""
        job = await self.pool.enqueue_job("hevy_sync", user_id, _job_id=hevy_sync_job_id(user_id))
        return job is not None

    async def enqueue_hevy_summary(self, workout_id: int) -> bool:
        """The Telegram summary of a new Hevy workout (P9.15). `False` while one is queued or
        running, or its result is kept."""
        job = await self.pool.enqueue_job(
            "notify_hevy_workout", workout_id, _job_id=hevy_summary_job_id(workout_id)
        )
        return job is not None

    async def enqueue_hevy_sync_body(self, user_id: int) -> bool:
        """Read the user's Hevy body measurements (P9.16), for `PUT /v1/me/hevy` and the daily
        run. `False` while one is queued, waiting or running."""
        job = await self.pool.enqueue_job(
            "hevy_sync_body", user_id, _job_id=hevy_body_job_id(user_id)
        )
        return job is not None

    async def enqueue_hevy_push_routines(self, user_id: int) -> bool:
        """Send the user's active program to Hevy as routines (P9.17), for the triggers of
        ADR 0040 ("Routine push") and the daily run. `False` while one is queued, waiting or
        running."""
        job = await self.pool.enqueue_job(
            "hevy_push_routines", user_id, _job_id=hevy_push_job_id(user_id)
        )
        return job is not None

    async def enqueue_program_review(self, user_id: int, review_date: date) -> bool:
        """The weekly review of the user's active program as of that Sunday (P9.5, ADR 0045).
        `False` while one is queued, waiting or running."""
        job = await self.pool.enqueue_job(
            "review_program", user_id, review_date, _job_id=program_review_job_id(user_id)
        )
        return job is not None

    async def enqueue_nutrition_review(self, user_id: int, review_date: date) -> bool:
        """The weekly review of the user's calorie and protein targets as of that Sunday (P9.6,
        ADR 0046). `False` while one is queued, waiting or running."""
        job = await self.pool.enqueue_job(
            "review_nutrition", user_id, review_date, _job_id=nutrition_review_job_id(user_id)
        )
        return job is not None

    async def enqueue_health_import_read(self, import_id: int) -> bool:
        """The read of an import whose whole file is there (P9.3, ADR 0050)."""
        job = await self.pool.enqueue_job(
            "health_import_read", import_id, _job_id=health_import_job_id(import_id)
        )
        return job is not None

    async def coach_event(self, job: str, object_id: int) -> None:
        """Queue a coach job once per object (the job id dedupes; the worker's `notifications`
        claim dedupes the message itself)."""
        if job not in COACH_EVENT_JOBS:
            raise ValueError(f"unknown coach job {job!r}")
        await self.pool.enqueue_job(job, object_id, _job_id=f"{job}:{object_id}")


def redis_settings(settings: Settings) -> RedisSettings:
    return RedisSettings.from_dsn(settings.redis_url)


def create_arq_redis(settings: Settings) -> ArqRedis:
    """Connects lazily (unlike `arq.create_pool`), so the API starts even when Redis is down
    and `/health/ready` can report it."""
    client: ArqRedis = ArqRedis.from_url(
        settings.redis_url, socket_connect_timeout=2, socket_timeout=5
    )
    return client
