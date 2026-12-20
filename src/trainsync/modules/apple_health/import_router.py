"""`/v1/me/apple-health/imports`: open, list, read and cancel my imports of an Apple Health export,
and give an upload a new token (P9.3, ADR 0050).

An open checks, in this order: the size against `HEALTH_IMPORT_MAX_BYTES`, the user's import that
has not ended, the opens of the last 24 hours, the files of every user's open imports against
`HEALTH_IMPORT_TOTAL_BYTES`, and the free disk. The import's directory and empty file are made in
the transaction of its row. A cancel removes the directory after its commit.
"""

import math
from datetime import datetime, timedelta
from pathlib import Path as FilePath
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Path, Response, status
from sqlalchemy.exc import IntegrityError

from trainsync.core.deps import ClockDep, SessionmakerDep, SettingsDep
from trainsync.core.errors import UNAUTHORIZED, error
from trainsync.core.logging import get_logger
from trainsync.core.security import new_token, token_hash
from trainsync.core.settings import Settings
from trainsync.modules.apple_health.import_repository import ImportRepository, open_bytes
from trainsync.modules.apple_health.import_schemas import (
    FREE_BYTES_KEPT,
    IMPORT_ENDED,
    IMPORT_OPEN,
    IMPORTS_PATH,
    NO_ROOM,
    NO_ROOM_RETRY_S,
    NOT_FOUND,
    NOT_UPLOADING,
    OPENS_PER_DAY,
    PIECE_BYTES,
    ROW_DAYS,
    TOO_MANY_IMPORTS,
    UPLOAD_HOURS,
    UPLOAD_PATH,
    ImportCounts,
    ImportListOut,
    ImportOpenedOut,
    ImportOpenIn,
    ImportOut,
    ImportRefusalOut,
    ImportTokenOut,
    RefusalCode,
    fault_text,
    file_too_large,
    refusal_example,
)
from trainsync.modules.apple_health.models import (
    ENDED_STATES,
    HealthImport,
    ImportFault,
    ImportState,
)
from trainsync.modules.apple_health.refusals import ImportRefusedError, ImportRoute
from trainsync.modules.apple_health.upload import free_bytes, make_upload, remove_upload
from trainsync.modules.auth.dependencies import CurrentUser

log = get_logger(__name__)
# The window of `OPENS_PER_DAY`.
_DAY = timedelta(hours=24)

router = APIRouter(
    prefix=IMPORTS_PATH, tags=["me"], responses=UNAUTHORIZED, route_class=ImportRoute
)

ImportId = Annotated[int, Path(examples=[12])]

_NO_STORE = {
    "Cache-Control": {
        "description": "`no-store`: the answer holds a secret",
        "schema": {"type": "string"},
    }
}
NOT_FOUND_ANSWER = error("No import of yours has this id", NOT_FOUND)


def _refusal(description: str, *examples: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    """A documented refusal: its model and one example per case."""
    return {
        "description": description,
        "model": ImportRefusalOut,
        "content": {"application/json": {"examples": dict(examples)}},
    }


def _retry_after(description: str) -> dict[str, Any]:
    return {"Retry-After": {"description": description, "schema": {"type": "integer"}}}


def _refused(
    status_code: int,
    code: RefusalCode,
    detail: str,
    *,
    retry_after: int | None = None,
    **beside: int | ImportState,
) -> ImportRefusedError:
    headers = None if retry_after is None else {"Retry-After": str(retry_after)}
    refusal = ImportRefusalOut.model_validate({"code": code, "detail": detail, **beside})
    return ImportRefusedError(status_code, refusal, headers=headers)


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)


def _import_out(row: HealthImport, settings: Settings) -> ImportOut:
    fault = ImportFault(row.error) if row.error is not None else None
    return ImportOut(
        id=row.id,
        state=ImportState(row.state),
        size=row.size_bytes,
        received=row.received_bytes,
        read=row.read_bytes,
        attempts=row.attempts,
        created_at=row.created_at,
        expires_at=row.expires_at,
        uploaded_at=row.uploaded_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        counts=ImportCounts.model_validate(row.counts),
        error=fault,
        error_text=fault_text(fault, settings) if fault is not None else None,
    )


def _seconds_until(moment: datetime, now: datetime) -> int:
    return max(1, math.ceil((moment - now).total_seconds()))


@router.post(
    "",
    summary="Open an import of an Apple Health export",
    description=(
        "Opens an import of the file that the Health app's Export All Health Data makes, of "
        "`size` bytes, and answers, once, where to send the file and the value of the "
        "`Authorization` header to send it with. The browser sends the file in pieces of at "
        f"most `piece_bytes` ({PIECE_BYTES:,}) to `PUT <upload_url>/pieces/<offset>`, each at "
        "the byte where the upload stands, which `GET <upload_url>` answers. Those two routes "
        "take that token and nothing else, and the token opens no other route; it ends when the "
        f"import ends, and {UPLOAD_HOURS} hours after the open at the latest. Only its SHA-256 is "
        "stored.\n\n"
        "With the last piece the file is read on the server: weight, body fat percentage, lean "
        "body mass, height and resting heart rate as samples, steps and active energy as one "
        "total a day. The file is deleted when the import ends, however it ends.\n\n"
        "You have at most one import that has not ended, and open at most "
        f"{OPENS_PER_DAY} in 24 hours. The files of every user's imports that have not ended "
        "share a bound (`HEALTH_IMPORT_TOTAL_BYTES`), and the disk must keep "
        f"{FREE_BYTES_KEPT // (1024 * 1024)} MiB free beside them."
    ),
    status_code=status.HTTP_201_CREATED,
    response_model=ImportOpenedOut,
    responses={
        201: {"description": "The import, shown once with its token", "headers": _NO_STORE},
        409: _refusal(
            "You have an import that has not ended: `id` is that one",
            (
                RefusalCode.IMPORT_OPEN.value,
                refusal_example(RefusalCode.IMPORT_OPEN, IMPORT_OPEN, id=11),
            ),
        ),
        413: _refusal(
            "The file is larger than `HEALTH_IMPORT_MAX_BYTES`",
            (
                RefusalCode.TOO_LARGE.value,
                refusal_example(RefusalCode.TOO_LARGE, file_too_large(1024**3)),
            ),
        ),
        429: {
            **_refusal(
                f"You opened {OPENS_PER_DAY} imports in the last 24 hours",
                (
                    RefusalCode.TOO_MANY_IMPORTS.value,
                    refusal_example(RefusalCode.TOO_MANY_IMPORTS, TOO_MANY_IMPORTS),
                ),
            ),
            "headers": _retry_after("Seconds until the oldest of those is 24 hours old"),
        },
        503: {
            **_refusal(
                "The files of the imports that have not ended would pass "
                "`HEALTH_IMPORT_TOTAL_BYTES`, or the disk would keep less than "
                f"{FREE_BYTES_KEPT // (1024 * 1024)} MiB free",
                (RefusalCode.NO_ROOM.value, refusal_example(RefusalCode.NO_ROOM, NO_ROOM)),
            ),
            "headers": _retry_after(f"`{NO_ROOM_RETRY_S}`: an hour"),
        },
    },
)
async def open_import(
    principal: CurrentUser,
    body: ImportOpenIn,
    response: Response,
    sessionmaker: SessionmakerDep,
    clock: ClockDep,
    settings: SettingsDep,
) -> ImportOpenedOut:
    now = clock()
    if body.size > settings.health_import_max_bytes:
        raise _refused(
            status.HTTP_413_CONTENT_TOO_LARGE,
            RefusalCode.TOO_LARGE,
            file_too_large(settings.health_import_max_bytes),
        )
    root = FilePath(settings.health_import_dir)
    token = new_token()
    made: int | None = None
    try:
        async with sessionmaker.begin() as session:
            imports = ImportRepository(session, principal.user_id)
            await _may_open(imports, now)
            if await open_bytes(session) + body.size > settings.health_import_total_bytes:
                raise _no_room()
            if free_bytes(root) < body.size + FREE_BYTES_KEPT:
                raise _no_room()
            row = await imports.add(body.size, token_hash(token), now)
            made = row.id
            make_upload(root, row.id)
    except IntegrityError:  # another open of the user's came first
        async with sessionmaker() as session:
            current = await ImportRepository(session, principal.user_id).open_one()
        raise _open_already(current.id if current is not None else 0) from None
    except BaseException:
        if made is not None:  # the row went with the transaction: so does its directory, if any
            remove_upload(root, made)
        raise
    log.info("health_import_opened", user_id=principal.user_id, import_id=row.id, size=body.size)
    response.headers["Cache-Control"] = "no-store"
    return ImportOpenedOut(
        id=row.id,
        state=ImportState.UPLOADING,
        size=row.size_bytes,
        received=0,
        piece_bytes=PIECE_BYTES,
        upload_url=f"{settings.public_api_base_url}{UPLOAD_PATH}/{row.id}",
        authorization=f"Bearer {token}",
        expires_at=row.expires_at,
    )


async def _may_open(imports: ImportRepository, now: datetime) -> None:
    """Raises if the user has an import that has not ended, or opened `OPENS_PER_DAY` in the
    24 hours before `now`."""
    current = await imports.open_one()
    if current is not None:
        raise _open_already(current.id)
    opened = await imports.opened_since(now - _DAY)
    if len(opened) >= OPENS_PER_DAY:
        raise _refused(
            status.HTTP_429_TOO_MANY_REQUESTS,
            RefusalCode.TOO_MANY_IMPORTS,
            TOO_MANY_IMPORTS,
            retry_after=_seconds_until(opened[-OPENS_PER_DAY] + _DAY, now),
        )


def _open_already(import_id: int) -> ImportRefusedError:
    return _refused(status.HTTP_409_CONFLICT, RefusalCode.IMPORT_OPEN, IMPORT_OPEN, id=import_id)


def _no_room() -> ImportRefusedError:
    return _refused(
        status.HTTP_503_SERVICE_UNAVAILABLE,
        RefusalCode.NO_ROOM,
        NO_ROOM,
        retry_after=NO_ROOM_RETRY_S,
    )


@router.get(
    "",
    summary="My imports of Apple Health exports",
    description=(
        f"Your imports, newest first. An import's row is kept for {ROW_DAYS} days after it ended, "
        "then deleted; its file was deleted when it ended."
    ),
    response_model=ImportListOut,
)
async def list_imports(
    principal: CurrentUser, sessionmaker: SessionmakerDep, clock: ClockDep, settings: SettingsDep
) -> ImportListOut:
    async with sessionmaker() as session:
        rows = await ImportRepository(session, principal.user_id).listed(clock())
    return ImportListOut(imports=[_import_out(row, settings) for row in rows])


@router.get(
    "/{import_id}",
    summary="One of my imports",
    description=(
        "Where the import stands: how much of the file has arrived and has been read, and what "
        "the read stored and left out, by fixed codes; never a name, a value or a date from the "
        "file. `error` says why a failed import failed, `error_text` what that means."
    ),
    response_model=ImportOut,
    responses={404: NOT_FOUND_ANSWER},
)
async def get_import(
    principal: CurrentUser,
    import_id: ImportId,
    sessionmaker: SessionmakerDep,
    settings: SettingsDep,
) -> ImportOut:
    async with sessionmaker() as session:
        row = await ImportRepository(session, principal.user_id).get(import_id)
    if row is None:
        raise _not_found()
    return _import_out(row, settings)


@router.delete(
    "/{import_id}",
    summary="Cancel an import",
    description=(
        "Cancels an import that has not ended: its token stops at once, a read in progress "
        "stops, and its file is deleted. Samples and totals stored before stay."
    ),
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        204: {"description": "Cancelled"},
        404: NOT_FOUND_ANSWER,
        409: _refusal(
            "The import has ended: `state` says how",
            (
                RefusalCode.IMPORT_ENDED.value,
                refusal_example(
                    RefusalCode.IMPORT_ENDED, IMPORT_ENDED, state=ImportState.DONE.value
                ),
            ),
        ),
    },
)
async def cancel_import(
    principal: CurrentUser,
    import_id: ImportId,
    sessionmaker: SessionmakerDep,
    clock: ClockDep,
    settings: SettingsDep,
) -> Response:
    async with sessionmaker.begin() as session:
        imports = ImportRepository(session, principal.user_id)
        row = await imports.locked(import_id)
        if row is None:
            raise _not_found()
        if row.state in ENDED_STATES:
            raise _refused(
                status.HTTP_409_CONFLICT,
                RefusalCode.IMPORT_ENDED,
                IMPORT_ENDED,
                state=ImportState(row.state),
            )
        await imports.end(row, ImportState.CANCELLED, clock())
    remove_upload(FilePath(settings.health_import_dir), import_id)
    log.info("health_import_cancelled", user_id=principal.user_id, import_id=import_id, by="user")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{import_id}/token",
    summary="Give an upload a new token",
    description=(
        "For a page that was closed or reloaded during an upload: a new token for the same "
        "upload, shown once, with the bytes the server has. The token before it stops at once. "
        f"The end of the upload does not move: {UPLOAD_HOURS} hours after the open. The new "
        f"token opens `{UPLOAD_PATH}/<id>` and its pieces, as the first one did."
    ),
    status_code=status.HTTP_201_CREATED,
    response_model=ImportTokenOut,
    responses={
        201: {"description": "The new token, shown once", "headers": _NO_STORE},
        404: NOT_FOUND_ANSWER,
        409: _refusal(
            "The upload has ended: the whole file is there, or the import has ended",
            (
                RefusalCode.NOT_UPLOADING.value,
                refusal_example(RefusalCode.NOT_UPLOADING, NOT_UPLOADING),
            ),
        ),
    },
)
async def new_upload_token(
    principal: CurrentUser,
    import_id: ImportId,
    response: Response,
    sessionmaker: SessionmakerDep,
    clock: ClockDep,
) -> ImportTokenOut:
    token = new_token()
    async with sessionmaker.begin() as session:
        row = await ImportRepository(session, principal.user_id).locked(import_id)
        if row is None:
            raise _not_found()
        if row.state != ImportState.UPLOADING or row.expires_at <= clock():
            raise _refused(status.HTTP_409_CONFLICT, RefusalCode.NOT_UPLOADING, NOT_UPLOADING)
        row.token_hash = token_hash(token)
        await session.flush()
        received, expires_at = row.received_bytes, row.expires_at
    response.headers["Cache-Control"] = "no-store"
    return ImportTokenOut(authorization=f"Bearer {token}", expires_at=expires_at, received=received)
