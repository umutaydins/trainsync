"""`/v1/training/programs/{program_id}/versions`, `/diff` and `/revert`: a program's versions, the
typed difference between two of them, and going back to one (P9.4, ADR 0043)."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, status

from trainsync.core.deps import JobQueueDep, SessionmakerDep, SettingsDep
from trainsync.core.errors import UNAUTHORIZED, error
from trainsync.modules.auth.dependencies import CurrentUser
from trainsync.modules.training.models import ChangeSource, Program
from trainsync.modules.training.program_diff import diff, named_exercises
from trainsync.modules.training.program_schemas import ProgramOut
from trainsync.modules.training.program_snapshot import ProgramSnapshot
from trainsync.modules.training.program_version_schemas import (
    ProgramDiffOut,
    ProgramVersionOut,
    ProgramVersionPage,
    RevertIn,
)
from trainsync.modules.training.repository import (
    ExerciseRepository,
    ProgramRepository,
    ProgramWithoutDaysError,
)
from trainsync.modules.training.routes.programs import (
    NOT_FOUND,
    PROGRAM_ID_EXAMPLE,
    load_program,
    require_exercises,
)
from trainsync.modules.training.routes.workout_common import queue_routine_push
from trainsync.modules.training.schemas import ExerciseOut

router = APIRouter(prefix="/v1/training", tags=["training"])

VERSIONS_PAGE_DEFAULT = 50
VERSIONS_PAGE_MAX = 200
VERSION_NOT_FOUND = error("Unknown program, or no such version of it", "version not found")
# The version's content cannot be written: an exercise it plans is gone, or it has no days (P9.4,
# QA finding 2: `version has no days`).
REVERT_REFUSED = error(
    "A planned exercise does not exist, or the version has no days", "unknown exercise ids: [999]"
)

ProgramId = Annotated[int, Path(examples=[PROGRAM_ID_EXAMPLE])]


async def _require_program(repo: ProgramRepository, program_id: int) -> Program:
    """`404` for a program that is not the caller's, as for one that does not exist."""
    program = await repo.get(program_id)
    if program is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "program not found")
    return program


async def _content(repo: ProgramRepository, program_id: int, number: int) -> ProgramSnapshot:
    """The content of one version of the caller's program; `404` when it has no such version."""
    version = await repo.version(program_id, number)
    if version is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "version not found")
    return ProgramSnapshot.model_validate(version.snapshot)


@router.get(
    "/programs/{program_id}/versions",
    summary="List a program's versions",
    description=(
        "Every version of the program, newest first, keyset-paginated by number: pass "
        "`next_before` back as `before`. Each change of the program's content is one version: "
        "its creation, an edit that changed something, a revert (ADR 0043), or an approved or "
        "automatically applied proposal (ADR 0045)."
    ),
    response_model=ProgramVersionPage,
    responses={**UNAUTHORIZED, 404: NOT_FOUND},
)
async def list_program_versions(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    program_id: ProgramId,
    limit: Annotated[int, Query(ge=1, le=VERSIONS_PAGE_MAX)] = VERSIONS_PAGE_DEFAULT,
    before: Annotated[
        int | None,
        Query(
            ge=1,
            description="Versions below this number: `next_before` of the page before",
            examples=[3],
        ),
    ] = None,
) -> ProgramVersionPage:
    async with sessionmaker() as session:
        repo = ProgramRepository(session, principal.user_id)
        program = await _require_program(repo, program_id)
        rows, next_before = await repo.versions(program_id, limit, before)
    return ProgramVersionPage(
        program_id=program.id,
        current_version=program.current_version,
        items=[ProgramVersionOut.from_row(row) for row in rows],
        next_before=next_before,
    )


@router.get(
    "/programs/{program_id}/diff",
    summary="Compare two versions of a program",
    description=(
        "What changed from version `from` to version `to`, as a typed list: the program's name, "
        "goal and weeks, then each day by its place, with its exercises (ADR 0043). `from` equal "
        "to `to` gives no changes; `from` above `to` reads the change backwards. `exercises` "
        "holds every exercise the changes name."
    ),
    response_model=ProgramDiffOut,
    responses={**UNAUTHORIZED, 404: VERSION_NOT_FOUND},
)
async def diff_program_versions(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    program_id: ProgramId,
    from_version: Annotated[
        int, Query(alias="from", ge=1, description="The version to start from", examples=[2])
    ],
    to_version: Annotated[
        int, Query(alias="to", ge=1, description="The version to go to", examples=[3])
    ],
) -> ProgramDiffOut:
    async with sessionmaker() as session:
        repo = ProgramRepository(session, principal.user_id)
        await _require_program(repo, program_id)
        changes = diff(
            await _content(repo, program_id, from_version),
            await _content(repo, program_id, to_version),
        )
        ids = named_exercises(changes)
        known = await ExerciseRepository(session, principal.user_id).by_ids(ids)
    return ProgramDiffOut(
        program_id=program_id,
        from_version=from_version,
        to_version=to_version,
        changes=changes,
        exercises=[ExerciseOut.from_row(known[i]) for i in ids if i in known],
    )


@router.post(
    "/programs/{program_id}/revert",
    summary="Revert a program to an earlier version",
    description=(
        "The content of the given version becomes the program's content as a new version, "
        "which records the number it restored: the history only grows. Workouts keep their "
        "link to the day at the same place; the link to a removed day becomes null. When the "
        "content already equals that version's, nothing is written and the answer holds the "
        "current version."
    ),
    response_model=ProgramOut,
    responses={**UNAUTHORIZED, 400: REVERT_REFUSED, 404: VERSION_NOT_FOUND},
)
async def revert_program(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    settings: SettingsDep,
    queue: JobQueueDep,
    program_id: ProgramId,
    body: RevertIn,
) -> ProgramOut:
    async with sessionmaker.begin() as session:
        repo = ProgramRepository(session, principal.user_id)
        await _require_program(repo, program_id)
        content = await _content(repo, program_id, body.version)
        await require_exercises(session, principal.user_id, content)
        try:
            written = await repo.change(
                program_id,
                content,
                source=ChangeSource.USER,
                reason=body.reason,
                restores=body.version,
            )
        except ProgramWithoutDaysError:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "version has no days") from None
        if written is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "program not found")  # deleted since
        answer = await load_program(session, principal.user_id, program_id)
    # After the commit: a new version of the active program changes its routines (P9.17).
    if written.created and answer.active:
        await queue_routine_push(queue, settings, principal.user_id)
    return answer
