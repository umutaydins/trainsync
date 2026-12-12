"""`/v1/goals`: the caller's goals and their progress (P9.1, ADR 0042).

Goals live in the statistics, whose series the progress of every kind needs. Another user's goal
answers as one that does not exist (ADR 0035). The progress route is a stub on a router of its
own that nothing registers: P9.1 part 4 writes it and registers it.
"""

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Response, status
from fastapi.exceptions import RequestValidationError

from trainsync.core.deps import ClockDep, SessionmakerDep, SettingsDep
from trainsync.core.errors import UNAUTHORIZED, error
from trainsync.modules.auth.dependencies import CurrentUser
from trainsync.modules.stats.goal_schemas import (
    GoalIn,
    GoalList,
    GoalOut,
    GoalPatch,
    GoalProgressOut,
    target_error,
)
from trainsync.modules.stats.goals import ActiveGoalExistsError, GoalRepository
from trainsync.modules.stats.models import GoalKind
from trainsync.modules.training.repository import ExerciseRepository

router = APIRouter(prefix="/v1/goals", tags=["stats"], responses=UNAUTHORIZED)
progress_router = APIRouter(prefix="/v1/goals", tags=["stats"], responses=UNAUTHORIZED)

NOT_FOUND = error("No such goal of yours", "goal not found")
ACTIVE_EXISTS = error(
    "You have an active goal of this kind, or of this exercise for `e1rm`",
    "an active goal of this kind exists",
)
GoalId = Annotated[int, Path(examples=[7])]
GOAL_NOT_FOUND = "goal not found"
EXERCISE_NOT_FOUND = "exercise not found"
ACTIVE_GOAL_EXISTS = "an active goal of this kind exists"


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


@progress_router.get(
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
    raise NotImplementedError("P9.1 part 4")
