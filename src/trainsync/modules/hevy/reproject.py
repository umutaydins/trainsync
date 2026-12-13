"""The re-projection (P9.14 spec item 6; ADR 0040, "Raw plus projection"): a user's Hevy workouts
rebuilt from their raw copies, without a call to Hevy, after a re-link, once a template that had
no link has one (A19), and after the routine push stored a routine id that workouts name (P9.17,
plan section 3, step 7).

One transaction per workout, with the locks every writer of a Hevy workout takes: the connection
first, held exclusively, so it takes turns with the user's other Hevy writers (A39); the user's
program rows `FOR KEY SHARE`, so it takes turns with a program edit that removes a day (P9.17,
A7); the `workouts` row next (A7); and the raw copy read while they are held, so a re-projection
beside an apply of a newer copy projects the newer one. It queues nothing (A19) and sends nothing
(R6); the job queues the routine push after it changed a workout (P9.17).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.integrations.hevy.client import describe_validation_error
from trainsync.integrations.hevy.models import Workout
from trainsync.modules.hevy.apply import NOT_LIVE, Applied, AppliedEvent, counted, write_projection
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.hevy.workout_repository import HevyWorkoutRepository
from trainsync.modules.training.repository import ProgramRepository, WorkoutRepository

# The `kind` label of `hevy_sync_total` for this job (R16).
REPROJECT = "reproject"


class StoredWorkoutUnreadableError(Exception):
    """A stored copy that the model no longer reads. Its text says which workout, by Hevy's id,
    and where the copy differs, as the client's error does, and no value of it: arq logs it with
    the job's error line (P9.14 QA finding 1)."""


@dataclass(frozen=True, slots=True)
class Reprojected:
    workouts: int  # the user's Hevy workouts that use the template (all of them for `None`)
    changed: int  # of these, the ones with a row written


async def reproject(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    template_id: str | None,
    now: datetime,
) -> Reprojected | None:
    """Re-project the user's Hevy workouts that use `template_id` (all with `None`). None when
    the connection is gone or being removed: from then on nothing is written."""
    async with sessionmaker() as session:
        targets = await HevyWorkoutRepository(session, user_id).for_reprojection(template_id)
    return await reproject_these(sessionmaker, user_id, targets, now)


async def reproject_these(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    targets: Sequence[tuple[str, int]],
    now: datetime,
) -> Reprojected | None:
    """Re-project these (Hevy id, workout id) of the user's, one transaction each. None when the
    connection is gone or being removed: from then on nothing is written."""
    changed = 0
    for hevy_workout_id, workout_id in targets:
        applied = await _reproject_one(sessionmaker, user_id, hevy_workout_id, workout_id, now)
        if applied is NOT_LIVE:
            return None
        changed += applied.event is AppliedEvent.REPROJECTED
    return Reprojected(workouts=len(targets), changed=changed)


async def _reproject_one(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    hevy_workout_id: str,
    workout_id: int,
    now: datetime,
) -> Applied:
    async with sessionmaker.begin() as session:
        if not await HevyConnectionRepository(session, user_id).lock_live():
            return NOT_LIVE
        await ProgramRepository(session, user_id).hold_shared()  # before the workout (A7)
        # The workout next (A7); a workout deleted meanwhile is done.
        if await WorkoutRepository(session, user_id).lock(workout_id) is None:
            return counted(Applied(AppliedEvent.UNCHANGED))
        # Read while the workout is held: an apply of a newer copy has committed by now.
        raw = await HevyWorkoutRepository(session, user_id).raw_of(hevy_workout_id)
        if raw is None:  # pragma: no cover - the raw row goes only with the held workout
            return counted(Applied(AppliedEvent.UNCHANGED))
        try:
            workout = Workout.model_validate(raw)
        except ValidationError as exc:
            # Not chained: the validation error and its frames hold the copy's values.
            where = describe_validation_error(exc)
            raise StoredWorkoutUnreadableError(f"hevy workout {hevy_workout_id}: {where}") from None
        written = await write_projection(session, user_id, workout_id, workout, raw, now)
    if not written.changed:
        return counted(Applied(AppliedEvent.UNCHANGED))
    return counted(Applied(AppliedEvent.REPROJECTED), written.skipped)
