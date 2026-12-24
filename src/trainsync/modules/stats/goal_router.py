"""`/v1/goals`: the caller's goals and their progress (P9.1, ADR 0042).

Goals live in the statistics, whose series the progress of every kind needs (`goal_series.py`,
`projection.py`). Another user's goal answers as one that does not exist (ADR 0035).
"""

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Path, Query, Response, status
from fastapi.exceptions import RequestValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.core.deps import ClockDep, SessionmakerDep, SettingsDep
from trainsync.core.errors import UNAUTHORIZED, error
from trainsync.core.settings import Settings
from trainsync.modules.auth.dependencies import CurrentUser
from trainsync.modules.auth.service import Principal
from trainsync.modules.stats.goal_schemas import (
    GoalIn,
    GoalList,
    GoalOut,
    GoalPatch,
    GoalPointOut,
    GoalProgressOut,
    target_error,
)
from trainsync.modules.stats.goal_series import goal_scope, series_at
from trainsync.modules.stats.goals import ActiveGoalExistsError, GoalRepository
from trainsync.modules.stats.models import GOAL_UNITS, Goal, GoalKind
from trainsync.modules.stats.periods import local_today
from trainsync.modules.stats.projection import Progress, Series, project
from trainsync.modules.training.repository import ExerciseRepository

router = APIRouter(prefix="/v1/goals", tags=["stats"], responses=UNAUTHORIZED)

NOT_FOUND = error("No such goal of yours", "goal not found")
ACTIVE_EXISTS = error(
    "You have an active goal of this kind, or of this exercise for `e1rm`",
    "an active goal of this kind exists",
)
GoalId = Annotated[int, Path(examples=[7])]
GOAL_NOT_FOUND = "goal not found"
EXERCISE_NOT_FOUND = "exercise not found"
ACTIVE_GOAL_EXISTS = "an active goal of this kind exists"
CENT, TENTH = Decimal("0.01"), Decimal("0.1")


@router.post(
    "",
    summary="Set a goal",
    description=(
        "A goal of a kind, with a target in the kind's unit and an optional target date. An "
        "`e1rm` goal names an exercise: a built-in one or one of yours. At most one active goal "
        "per kind, and per exercise for `e1rm`."
    ),
    status_code=status.HTTP_201_CREATED,
    response_model=GoalOut,
    responses={
        400: error("The exercise is neither built-in nor yours", "exercise not found"),
        409: ACTIVE_EXISTS,
    },
)
async def create_goal(
    principal: CurrentUser, sessionmaker: SessionmakerDep, clock: ClockDep, body: GoalIn
) -> GoalOut:
    try:
        async with sessionmaker.begin() as session:
            if body.exercise_id is not None:  # only an `e1rm` goal has one (`GoalIn`)
                exercises = ExerciseRepository(session, principal.user_id)
                # Built-in or the caller's own: another user's exercise answers as a missing one.
                if await exercises.get(body.exercise_id) is None:
                    raise HTTPException(status.HTTP_400_BAD_REQUEST, EXERCISE_NOT_FOUND)
            goal = await GoalRepository(session, principal.user_id).add(
                body.kind, body.target, body.target_date, body.exercise_id, clock()
            )
            out = GoalOut.from_row(goal)
    except ActiveGoalExistsError:
        raise HTTPException(status.HTTP_409_CONFLICT, ACTIVE_GOAL_EXISTS) from None
    return out


@router.get(
    "",
    summary="List my goals",
    description="By `id`; `active` filters, omitted lists all.",
    response_model=GoalList,
)
async def list_goals(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    active: Annotated[bool | None, Query(description="Omitted: active and inactive")] = None,
) -> GoalList:
    async with sessionmaker() as session:
        goals = await GoalRepository(session, principal.user_id).list(active)
        return GoalList(items=[GoalOut.from_row(goal) for goal in goals])


@router.get(
    "/{goal_id}",
    summary="Get one of my goals",
    response_model=GoalOut,
    responses={404: NOT_FOUND},
)
async def get_goal(
    principal: CurrentUser, sessionmaker: SessionmakerDep, goal_id: GoalId
) -> GoalOut:
    async with sessionmaker() as session:
        goal = await GoalRepository(session, principal.user_id).get(goal_id)
        if goal is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, GOAL_NOT_FOUND)
        return GoalOut.from_row(goal)


@router.patch(
    "/{goal_id}",
    summary="Change one of my goals",
    description=(
        "Changes the target, the target date (null clears it) or whether the goal is active; "
        "the kind and the exercise never change. A target is checked against the goal's kind."
    ),
    response_model=GoalOut,
    responses={404: NOT_FOUND, 409: ACTIVE_EXISTS},
)
async def update_goal(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    clock: ClockDep,
    goal_id: GoalId,
    body: GoalPatch,
) -> GoalOut:
    try:
        async with sessionmaker.begin() as session:
            goals = GoalRepository(session, principal.user_id)
            goal = await goals.get(goal_id)
            if goal is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, GOAL_NOT_FOUND)
            if body.target is not None:
                _check_target(GoalKind(goal.kind), body.target)
                goal.target = body.target
            if "target_date" in body.model_fields_set:
                goal.target_date = body.target_date
            if body.active is not None:
                goal.active = body.active
            if body.model_fields_set:
                goal.updated_at = clock()
            await goals.save()
            out = GoalOut.from_row(goal)
    except ActiveGoalExistsError:
        raise HTTPException(status.HTTP_409_CONFLICT, ACTIVE_GOAL_EXISTS) from None
    return out


@router.delete(
    "/{goal_id}",
    summary="Delete one of my goals",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={204: {"description": "Deleted"}, 404: NOT_FOUND},
)
async def delete_goal(
    principal: CurrentUser, sessionmaker: SessionmakerDep, goal_id: GoalId
) -> Response:
    async with sessionmaker.begin() as session:
        deleted = await GoalRepository(session, principal.user_id).delete(goal_id)
    if not deleted:
        raise HTTPException(status.HTTP_404_NOT_FOUND, GOAL_NOT_FOUND)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _check_target(kind: GoalKind, target: Decimal) -> None:
    """A changed target must fit the goal's own kind: 422, in the form of every validation error."""
    if (problem := target_error(kind, target)) is not None:
        raise RequestValidationError(
            [
                {
                    "type": "value_error",
                    "loc": ("body", "target"),
                    "msg": f"Value error, {problem}",
                    "input": target,
                }
            ]
        )


@router.get(
    "/{goal_id}/progress",
    summary="Progress of one of my goals",
    description=(
        "The kind's series as of today in your time zone: the trend weight or trend body fat "
        "of the last 28 days, the best e1RM per day of the last 28 days, or the weekly total "
        "of the 8 complete ISO weeks before this one (tonnage of working sets, running "
        "distance). A least-squares line through it gives the rate per week, the value at the "
        "target date and the date the target is reached. With too little data `status` is "
        "`insufficient_data` and the projected numbers are null."
    ),
    response_model=GoalProgressOut,
    responses={404: NOT_FOUND},
)
async def goal_progress(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    settings: SettingsDep,  # `STATS_E1RM_MAX_REPS`
    clock: ClockDep,
    goal_id: GoalId,
) -> GoalProgressOut:
    async with sessionmaker() as session:
        goal = await GoalRepository(session, principal.user_id).get(goal_id)
        if goal is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, GOAL_NOT_FOUND)
        return await progress_of(session, principal, settings, clock(), goal)


async def progress_of(
    session: AsyncSession, principal: Principal, settings: Settings, at: datetime, goal: Goal
) -> GoalProgressOut:
    """The answer of `GET /v1/goals/{goal_id}/progress` for a goal of the user's, for the worker's
    weekly message too (P9.9)."""
    zone = ZoneInfo(principal.timezone)
    as_of = local_today(at, zone)
    scope = await goal_scope(session, principal.user_id, zone)
    max_reps = settings.stats_e1rm_max_reps
    now = await series_at(session, scope, goal, max_reps, as_of)
    # The start is computed as of the local day the goal was set, never stored.
    then = await series_at(session, scope, goal, max_reps, local_today(goal.created_at, zone))
    progress = project(now, then.current, float(goal.target), goal.target_date)
    return _progress_out(goal, as_of, now, then.current, progress)


def _progress_out(
    goal: Goal, as_of: date, now: Series, start: float | None, progress: Progress
) -> GoalProgressOut:
    kind = GoalKind(goal.kind)
    return GoalProgressOut(
        goal_id=goal.id,
        kind=kind,
        unit=GOAL_UNITS[kind],
        as_of=as_of,
        status=progress.status,
        target=goal.target,
        target_date=goal.target_date,
        start=_rounded(start),
        current=_rounded(now.current),
        progress_pct=_rounded(progress.progress_pct, TENTH),
        rate_per_week=_rounded(progress.rate_per_week),
        projected_value=_rounded(progress.projected_value),
        projected_date=progress.projected_date,
        on_track=progress.on_track,
        points=[GoalPointOut(date=d, value=_round(v)) for d, v in now.points],
    )


def _round(value: float, step: Decimal = CENT) -> Decimal:
    """Half up to `step`, only in the answer (the `Decimal` of the float's shortest text); a zero
    is never written as -0.0."""
    rounded = Decimal(str(value)).quantize(step, ROUND_HALF_UP)
    return abs(rounded) if rounded.is_zero() else rounded


def _rounded(value: float | None, step: Decimal = CENT) -> Decimal | None:
    return None if value is None else _round(value, step)
