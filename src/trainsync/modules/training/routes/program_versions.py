"""`/v1/training/programs/{program_id}/versions`, `/diff` and `/revert`: a program's versions, the
typed difference between two of them, and going back to one (P9.4, ADR 0043)."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.core.deps import SessionmakerDep
from trainsync.core.errors import UNAUTHORIZED, error
from trainsync.modules.auth.dependencies import CurrentUser
from trainsync.modules.training.program_schemas import ProgramOut
from trainsync.modules.training.program_version_schemas import (
    ProgramDiffOut,
    ProgramVersionPage,
    RevertIn,
)
from trainsync.modules.training.repository import ProgramRepository
from trainsync.modules.training.routes.programs import (
    NOT_FOUND,
    PROGRAM_ID_EXAMPLE,
    UNKNOWN_EXERCISE,
)

router = APIRouter(prefix="/v1/training", tags=["training"])

VERSIONS_PAGE_DEFAULT = 50
VERSIONS_PAGE_MAX = 200
VERSION_NOT_FOUND = error("Unknown program, or no such version of it", "version not found")

ProgramId = Annotated[int, Path(examples=[PROGRAM_ID_EXAMPLE])]


async def _require_program(session: AsyncSession, user_id: int, program_id: int) -> None:
    """`404` for a program that is not the caller's, as for one that does not exist."""
    if await ProgramRepository(session, user_id).get(program_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "program not found")


@router.get(
    "/programs/{program_id}/versions",
    summary="List a program's versions",
    description=(
        "Every version of the program, newest first, keyset-paginated by number: pass "
        "`next_before` back as `before`. Each change of the program's content is one version: "
        "its creation, an edit that changed something, a revert (ADR 0043)."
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
        await _require_program(session, principal.user_id, program_id)
    raise NotImplementedError("P9.4 part 3")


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
        await _require_program(session, principal.user_id, program_id)
    raise NotImplementedError("P9.4 part 3")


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
    responses={**UNAUTHORIZED, 400: UNKNOWN_EXERCISE, 404: VERSION_NOT_FOUND},
)
async def revert_program(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    program_id: ProgramId,
    body: RevertIn,
) -> ProgramOut:
    async with sessionmaker.begin() as session:
        await _require_program(session, principal.user_id, program_id)
        raise NotImplementedError("P9.4 part 3")
