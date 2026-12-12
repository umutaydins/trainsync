"""Hevy exercise links written straight into the table, a user's links and exercises as plain
values, and the ctx of a Hevy job (P9.13)."""

from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.hevy import NOW
from trainsync.core.clock import Clock
from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import JobQueue
from trainsync.entrypoints.worker.settings import routine_note
from trainsync.integrations.hevy.client import HevyClient
from trainsync.modules.hevy.access import HevyAccess
from trainsync.modules.hevy.models import HevyExerciseLink, LinkOrigin
from trainsync.modules.hevy.tasks import HEVY_CTX_KEY, HevyDeps
from trainsync.modules.training.models import Exercise

# The columns `links_of` gives, besides the template id it is keyed by.
LINK_COLUMNS = (
    "exercise_id",
    "hevy_title",
    "hevy_type",
    "hevy_primary_muscle",
    "hevy_secondary_muscles",
    "hevy_equipment",
    "origin",
    "updated_at",
)
EXERCISE_COLUMNS = (
    "id",
    "slug",
    "name",
    "primary_muscle",
    "secondary_muscles",
    "equipment",
    "movement_pattern",
    "is_custom",
)


# The note of a routine as the worker gives it with `BOT_LANG=en` (P9.17).
ENGLISH_NOTE = partial(routine_note, "en")


class NoQueue:
    """For a job that must queue nothing: every enqueue fails the test."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"no job may be queued here ({name})")


class SummaryQueue(NoQueue):
    """For a sync that may queue the summary of a new workout (P9.15): records the summaries
    queued; every other enqueue fails the test."""

    def __init__(self) -> None:
        self.summaries: list[int] = []

    async def enqueue_hevy_summary(self, workout_id: int) -> bool:
        self.summaries.append(workout_id)
        return True


def job_ctx(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy: HevyClient,
    job_id: str,
    *,
    queue: JobQueue | None = None,
    clock: Clock = lambda: NOW,
    enabled: bool = True,
    access: HevyAccess | None = None,
    backfill_pages: int = 20,
    sync_interval_minutes: int = 15,
    events_overlap: timedelta = timedelta(minutes=60),
    summary_max_age: timedelta = timedelta(minutes=90),
    strava_match: timedelta = timedelta(minutes=20),
    body_pages: int = 3,
    note: Callable[[str | None], str] = ENGLISH_NOTE,
) -> dict[str, Any]:
    """arq's ctx as the worker's `startup` fills it for the Hevy jobs (the defaults of
    `HEVY_BACKFILL_PAGES_PER_JOB`, `HEVY_SYNC_INTERVAL_MINUTES`, `HEVY_EVENTS_OVERLAP_MINUTES`,
    `HEVY_SUMMARY_MAX_AGE_MINUTES`, `HEVY_STRAVA_MATCH_MINUTES` and `HEVY_BODY_PAGES`)."""
    access = access or HevyAccess(sessionmaker, cipher, hevy, enabled=enabled)
    deps = HevyDeps(
        sessionmaker,
        access,
        clock,
        queue or NoQueue(),
        enabled,
        backfill_pages=backfill_pages,
        sync_interval_minutes=sync_interval_minutes,
        events_overlap=events_overlap,
        summary_max_age=summary_max_age,
        strava_match=strava_match,
        body_pages=body_pages,
        routine_note=note,
    )
    return {HEVY_CTX_KEY: deps, "job_id": job_id}


async def link_template(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    template_id: str,
    *,
    origin: LinkOrigin,
    exercise_id: int | None = None,
    title: str = "Bench Press (Barbell)",
    hevy_type: str = "weight_reps",
    primary: str | None = "chest",
    secondary: Sequence[str] = (),
    equipment: str | None = "barbell",
    updated_at: datetime = NOW,
) -> None:
    """A link straight into the table; the user's connection must exist."""
    async with sessionmaker.begin() as session:
        await session.execute(
            insert(HevyExerciseLink).values(
                user_id=user_id,
                hevy_template_id=template_id,
                exercise_id=exercise_id,
                hevy_title=title,
                hevy_type=hevy_type,
                hevy_primary_muscle=primary,
                hevy_secondary_muscles=list(secondary),
                hevy_equipment=equipment,
                origin=origin.value,
                updated_at=updated_at,
            )
        )


async def links_of(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int
) -> dict[str, dict[str, object]]:
    """The user's links by template id."""
    async with sessionmaker() as session:
        rows = await session.scalars(
            select(HevyExerciseLink).where(HevyExerciseLink.user_id == user_id)
        )
        return {
            row.hevy_template_id: {column: getattr(row, column) for column in LINK_COLUMNS}
            for row in rows
        }


async def exercises_of(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int
) -> list[dict[str, object]]:
    """The user's own exercises, by slug."""
    async with sessionmaker() as session:
        rows = await session.scalars(
            select(Exercise).where(Exercise.user_id == user_id).order_by(Exercise.slug)
        )
        return [{column: getattr(row, column) for column in EXERCISE_COLUMNS} for row in rows]


async def builtin_id(sessionmaker: async_sessionmaker[AsyncSession], slug: str) -> int:
    async with sessionmaker() as session:
        found = await session.scalar(
            select(Exercise.id).where(Exercise.slug == slug, Exercise.user_id.is_(None))
        )
    assert found is not None, slug
    return int(found)


async def slug_of(
    sessionmaker: async_sessionmaker[AsyncSession], exercise_id: int | None
) -> str | None:
    if exercise_id is None:
        return None
    async with sessionmaker() as session:
        found: str | None = await session.scalar(
            select(Exercise.slug).where(Exercise.id == exercise_id)
        )
        return found


async def own_exercise(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, slug: str, name: str
) -> int:
    """A custom exercise of the user, as `POST /v1/training/exercises` makes one."""
    async with sessionmaker.begin() as session:
        exercise = Exercise(
            user_id=user_id,
            slug=slug,
            name=name,
            primary_muscle="chest",
            secondary_muscles=[],
            equipment="dumbbell",
            is_custom=True,
        )
        session.add(exercise)
        await session.flush()
        return exercise.id
