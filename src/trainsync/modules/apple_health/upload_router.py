"""`/v1/health/imports/{import_id}`: the upload of an import's file, straight from the browser
(P9.3, ADR 0050, ADR 0011's update).

The import's own token is the credential, and the only one: a scheme of its own in the API
document. It opens these two routes of its import and nothing else, and no session token, API key
or health token opens them. The credential is checked first, with one answer for every refusal,
before the body is read. The body of a piece is never declared as a parameter: the route reads it
as it comes, and no answer of the framework can repeat it.

A piece is written to the import's file as it comes and counted afterwards, under the import's
row: a crash in between leaves bytes beyond the count, and the next pieces are written over them.
With the last piece the import is `queued` and its read is queued (`tasks.py`).
"""

from dataclasses import dataclass
from pathlib import Path as FilePath
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import ClientDisconnect

from trainsync.core.deps import ClockDep, JobQueueDep, SessionmakerDep, SettingsDep
from trainsync.core.jobs import JobQueue
from trainsync.core.logging import get_logger
from trainsync.core.metrics import HEALTH_IMPORT_BYTES_RECEIVED
from trainsync.core.security import token_hash
from trainsync.modules.apple_health.import_repository import count_piece, import_for_token
from trainsync.modules.apple_health.import_schemas import (
    CREDENTIAL_REFUSED,
    FREE_BYTES_KEPT,
    IMPORTS_PATH,
    LENGTH_REQUIRED,
    NO_ROOM,
    NO_ROOM_RETRY_S,
    NOT_STORED,
    PIECE_BYTES,
    PIECE_TOO_LARGE,
    REFUSAL_EXAMPLE,
    UPLOAD_PATH,
    ImportRefusalOut,
    RefusalCode,
    UploadStateOut,
    refusal_example,
    wrong_offset,
)
from trainsync.modules.apple_health.models import HealthImport, ImportState
from trainsync.modules.apple_health.refusals import ImportRefusedError, ImportRoute
from trainsync.modules.apple_health.upload import (
    PieceFault,
    PieceNotStoredError,
    free_bytes,
    upload_file,
    write_piece,
)

log = get_logger(__name__)

_import_token = HTTPBearer(
    scheme_name="HealthImportToken",
    auto_error=False,
    description=(
        f"The token of `POST {IMPORTS_PATH}` or of its `/token`, which opens "
        f"`GET {UPLOAD_PATH}/{{import_id}}` and "
        f"`PUT {UPLOAD_PATH}/{{import_id}}/pieces/{{offset}}` of its import alone."
    ),
)
# The largest id a row can have (bigint): another one names no import.
_MAX_ID = 2**63 - 1

router = APIRouter(prefix=UPLOAD_PATH, tags=["me"], route_class=ImportRoute)

REFUSED = {
    "description": (
        "Not the token of this import: none, malformed, unknown, replaced, of another import, run "
        "out, of an import that has ended or of an account that is deleted; or a session token, "
        "an API key or a health token. The same answer for each, before the body is read"
    ),
    "model": ImportRefusalOut,
    "content": {
        "application/json": {
            "examples": {
                RefusalCode.CREDENTIAL_REFUSED.value: refusal_example(
                    RefusalCode.CREDENTIAL_REFUSED, CREDENTIAL_REFUSED
                )
            }
        }
    },
    "headers": {"WWW-Authenticate": {"description": "`Bearer`", "schema": {"type": "string"}}},
}


def _id_of(request: Request) -> int | None:
    """The import the path names, read before FastAPI reads it: a credential is refused before
    anything about the request is."""
    raw = request.path_params.get("import_id", "")
    if not (isinstance(raw, str) and raw.isascii() and raw.isdecimal()):
        return None
    number = int(raw)
    return number if 0 < number <= _MAX_ID else None


@dataclass(frozen=True, slots=True)
class TokenUpload:
    """The import the token opens, as the look-up found it, and the token's SHA-256."""

    row: HealthImport
    token_hash: bytes


async def _upload_of(
    request: Request,
    sessionmaker: SessionmakerDep,
    clock: ClockDep,
    bearer: Annotated[HTTPAuthorizationCredentials | None, Security(_import_token)],
) -> TokenUpload:
    """The import whose token was sent, if it is the one the path names. No transaction stays
    open: the piece is written before its count takes the row."""
    import_id = _id_of(request)
    if bearer is None or import_id is None:
        raise _refused()
    hashed = token_hash(bearer.credentials)
    async with sessionmaker() as session:
        found = await import_for_token(session, hashed, import_id, clock())
    if found is None:
        raise _refused()
    return TokenUpload(found, hashed)


UploadOf = Annotated[TokenUpload, Depends(_upload_of)]


def _refused() -> ImportRefusedError:
    """One answer for every credential that is not this import's."""
    return ImportRefusedError(
        status.HTTP_401_UNAUTHORIZED,
        ImportRefusalOut(code=RefusalCode.CREDENTIAL_REFUSED, detail=CREDENTIAL_REFUSED),
        headers={"WWW-Authenticate": "Bearer"},
    )


def _refusal_of(
    status_code: int, code: RefusalCode, detail: str, received: int | None = None
) -> ImportRefusedError:
    headers = {"Retry-After": str(NO_ROOM_RETRY_S)} if code is RefusalCode.NO_ROOM else None
    return ImportRefusedError(
        status_code,
        ImportRefusalOut(code=code, detail=detail, received=received),
        headers=headers,
    )


def _state_of(row: HealthImport) -> UploadStateOut:
    return UploadStateOut(
        id=row.id,
        state=ImportState(row.state),
        size=row.size_bytes,
        received=row.received_bytes,
        piece_bytes=PIECE_BYTES,
        expires_at=row.expires_at,
    )


def _length_of(request: Request) -> int | None:
    """The piece's bytes, as its `Content-Length` says: digits, nothing else."""
    raw = request.headers.get("content-length", "")
    return int(raw) if raw.isascii() and raw.isdecimal() else None


async def _queue_read(queue: JobQueue, import_id: int) -> None:
    """The read of a whole file. A queue that cannot be reached is no fault of the piece: the same
    piece sent again queues it again, and so does the sweep once it has waited five minutes."""
    try:
        await queue.enqueue_health_import_read(import_id)
    except Exception as error:  # the piece is stored: the queue is told again later
        log.warning("health_import_queue_failed", import_id=import_id, error=type(error).__name__)


def _refusal(description: str, *examples: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        "description": description,
        "model": ImportRefusalOut,
        "content": {"application/json": {"examples": dict(examples)}},
    }


@router.get(
    "/{import_id}",
    summary="How much of my upload has arrived",
    description=(
        "How many bytes of the file the server has (`received`), so that the sender goes on "
        "from there after a break. Takes the import's own token in `Authorization: Bearer …` "
        "and no other credential."
    ),
    response_model=UploadStateOut,
    responses={401: REFUSED},
)
async def upload_state(
    upload: UploadOf, import_id: Annotated[int, Path(examples=[12])]
) -> UploadStateOut:
    return _state_of(upload.row)


@router.put(
    "/{import_id}/pieces/{offset}",
    summary="Send a piece of my upload",
    description=(
        "Takes the next bytes of the file as the body, at most "
        f"{PIECE_BYTES:,}, and stores them at `offset`. Takes the import's own token in "
        "`Authorization: Bearer …` and no other credential, and any `Content-Type`.\n\n"
        "In this order, the first that holds answers:\n\n"
        "1. `401` for a token that is not this import's, before the body is read.\n"
        "2. `411` without a `Content-Length`.\n"
        "3. `200` with nothing stored for a piece that lies wholly before `received`: a piece "
        "sent again changes nothing.\n"
        "4. `409` for a piece that does not start at `received`: send the one that does.\n"
        f"5. `413` for a piece of more than {PIECE_BYTES:,} bytes, or one that ends after the "
        "size the import was opened with.\n"
        f"6. `503` when the disk would keep less than {FREE_BYTES_KEPT // (1024 * 1024)} MiB "
        "free, or the piece could not be stored; nothing of it counts, and it is sent again.\n"
        "7. `200`: stored, with the new `received`. The last piece makes the import `queued`, "
        "and the file is read.\n\n"
        "A piece of 0 bytes at `received` changes nothing. After a break, `GET` the upload's "
        "address and go on from `received`."
    ),
    response_model=UploadStateOut,
    responses={
        200: {"description": "Stored, or sent before and changed nothing"},
        401: REFUSED,
        409: _refusal(
            "The piece does not start where the upload stands: `received` says where it does",
            (RefusalCode.WRONG_OFFSET.value, {"value": REFUSAL_EXAMPLE}),
        ),
        411: _refusal(
            "No `Content-Length`",
            (
                RefusalCode.LENGTH_REQUIRED.value,
                refusal_example(RefusalCode.LENGTH_REQUIRED, LENGTH_REQUIRED),
            ),
        ),
        413: _refusal(
            f"More than {PIECE_BYTES:,} bytes, or past the size the import was opened with",
            (
                RefusalCode.TOO_LARGE.value,
                refusal_example(RefusalCode.TOO_LARGE, PIECE_TOO_LARGE),
            ),
        ),
        503: {
            **_refusal(
                "`no_room`: the disk would keep less than "
                f"{FREE_BYTES_KEPT // (1024 * 1024)} MiB free, or is full; `not_stored`: the "
                "piece could not be written or counted for another reason. Nothing of it counts",
                (RefusalCode.NO_ROOM.value, refusal_example(RefusalCode.NO_ROOM, NO_ROOM)),
                (
                    RefusalCode.NOT_STORED.value,
                    refusal_example(RefusalCode.NOT_STORED, NOT_STORED),
                ),
            ),
            "headers": {
                "Retry-After": {
                    "description": f"With `no_room` alone: `{NO_ROOM_RETRY_S}`, an hour",
                    "schema": {"type": "integer"},
                }
            },
        },
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/octet-stream": {
                    "schema": {"type": "string", "format": "binary"},
                    "example": "(the next bytes of the file)",
                }
            },
        }
    },
)
async def put_piece(
    request: Request,
    upload: UploadOf,
    import_id: Annotated[int, Path(examples=[12])],
    offset: Annotated[int, Path(ge=0, examples=[3 * PIECE_BYTES])],
    sessionmaker: SessionmakerDep,
    clock: ClockDep,
    settings: SettingsDep,
    queue: JobQueueDep,
) -> UploadStateOut:
    row = upload.row
    length = _length_of(request)
    if length is None:
        raise _refusal_of(
            status.HTTP_411_LENGTH_REQUIRED, RefusalCode.LENGTH_REQUIRED, LENGTH_REQUIRED
        )
    if offset + length <= row.received_bytes:  # sent before: nothing changes
        if row.state == ImportState.QUEUED:
            await _queue_read(queue, row.id)
        return _state_of(row)
    if offset != row.received_bytes:
        raise _refusal_of(
            status.HTTP_409_CONFLICT,
            RefusalCode.WRONG_OFFSET,
            wrong_offset(row.received_bytes),
            received=row.received_bytes,
        )
    if length > PIECE_BYTES or offset + length > row.size_bytes:
        raise _refusal_of(status.HTTP_413_CONTENT_TOO_LARGE, RefusalCode.TOO_LARGE, PIECE_TOO_LARGE)
    root = FilePath(settings.health_import_dir)
    if free_bytes(root) - length < FREE_BYTES_KEPT:
        raise _refusal_of(status.HTTP_503_SERVICE_UNAVAILABLE, RefusalCode.NO_ROOM, NO_ROOM)
    await _write(request, row, offset, length, root)
    try:
        async with sessionmaker.begin() as session:
            done = await count_piece(session, upload.token_hash, row.id, offset, length, clock())
    except SQLAlchemyError as error:
        log.error(
            "health_import_piece_failed",
            import_id=row.id,
            reason="database",
            error=type(error).__name__,
        )
        raise _refusal_of(
            status.HTTP_503_SERVICE_UNAVAILABLE, RefusalCode.NOT_STORED, NOT_STORED
        ) from None
    if done is None:  # the import ended, or its token went, while the piece was written
        raise _refused()
    if not done.counted:
        raise _refusal_of(
            status.HTTP_409_CONFLICT,
            RefusalCode.WRONG_OFFSET,
            wrong_offset(done.row.received_bytes),
            received=done.row.received_bytes,
        )
    HEALTH_IMPORT_BYTES_RECEIVED.inc(length)
    if done.row.state == ImportState.QUEUED:
        log.info("health_import_uploaded", user_id=done.row.user_id, import_id=row.id)
        await _queue_read(queue, row.id)
    return _state_of(done.row)


async def _write(
    request: Request, row: HealthImport, offset: int, length: int, root: FilePath
) -> None:
    """The piece into the import's file, or the refusal that says why it is not there."""
    try:
        await write_piece(upload_file(root, row.id), offset, length, request.stream())
    except PieceNotStoredError as error:
        if error.fault is PieceFault.GONE:  # the import has ended: its file went with it
            raise _refused() from None
        if error.fault is PieceFault.TOO_LARGE:
            raise _refusal_of(
                status.HTTP_413_CONTENT_TOO_LARGE, RefusalCode.TOO_LARGE, PIECE_TOO_LARGE
            ) from None
        if error.fault in (PieceFault.NO_ROOM, PieceFault.FAILED):
            reason = "no_room" if error.fault is PieceFault.NO_ROOM else "disk"
            log.error(
                "health_import_piece_failed", import_id=row.id, reason=reason, error=error.error
            )
        if error.fault is PieceFault.NO_ROOM:
            raise _refusal_of(
                status.HTTP_503_SERVICE_UNAVAILABLE, RefusalCode.NO_ROOM, NO_ROOM
            ) from None
        raise _refusal_of(
            status.HTTP_503_SERVICE_UNAVAILABLE, RefusalCode.NOT_STORED, NOT_STORED
        ) from None
    except ClientDisconnect:  # the body broke off: whoever sent it is gone
        raise _refusal_of(
            status.HTTP_503_SERVICE_UNAVAILABLE, RefusalCode.NOT_STORED, NOT_STORED
        ) from None
