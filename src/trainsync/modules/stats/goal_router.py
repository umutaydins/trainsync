"""`/v1/goals`: the caller's goals and their progress (P9.1, ADR 0042).

Goals live in the statistics, whose series the progress of every kind needs. The routes are not
registered yet: P9.1 part 3 registers them and writes the bodies of create, list, get, update and
delete; part 4 writes the progress.
"""

from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status

from trainsync.core.deps import ClockDep, SessionmakerDep, SettingsDep
from trainsync.core.errors import UNAUTHORIZED, error
from trainsync.modules.auth.dependencies import CurrentUser
from trainsync.modules.stats.goal_schemas import (
    GoalIn,
    GoalList,
    GoalOut,
    GoalPatch,
    GoalProgressOut,
)

router = APIRouter(prefix="/v1/goals", tags=["stats"], responses=UNAUTHORIZED)

NOT_FOUND = error("No such goal of yours", "goal not found")
ACTIVE_EXISTS = error(
    "You have an active goal of this kind, or of this exercise for `e1rm`",
    "an active goal of this kind exists",
)
GoalId = Annotated[int, Path(examples=[7])]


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
    principal: CurrentUser, sessionmaker: SessionmakerDep, body: GoalIn
) -> GoalOut:
    raise NotImplementedError("P9.1 part 3")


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
    raise NotImplementedError("P9.1 part 3")


@router.get(
    "/{goal_id}",
    summary="Get one of my goals",
    response_model=GoalOut,
    responses={404: NOT_FOUND},
)
async def get_goal(
    principal: CurrentUser, sessionmaker: SessionmakerDep, goal_id: GoalId
) -> GoalOut:
    raise NotImplementedError("P9.1 part 3")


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
    principal: CurrentUser, sessionmaker: SessionmakerDep, goal_id: GoalId, body: GoalPatch
) -> GoalOut:
    raise NotImplementedError("P9.1 part 3")


@router.delete(
    "/{goal_id}",
    summary="Delete one of my goals",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={204: {"description": "Deleted"}, 404: NOT_FOUND},
)
async def delete_goal(
    principal: CurrentUser, sessionmaker: SessionmakerDep, goal_id: GoalId
) -> Response:
    raise NotImplementedError("P9.1 part 3")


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
    raise NotImplementedError("P9.1 part 4")
