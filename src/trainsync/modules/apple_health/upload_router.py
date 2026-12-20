"""`/v1/health/imports/{import_id}`: the upload of an import's file, straight from the browser
(P9.3, ADR 0050, ADR 0011's update).

The import's own token is the credential, and the only one: a scheme of its own in the API
document. It opens these two routes of its import and nothing else, and no session token, API key
or health token opens them. The credential is checked first, with one answer for every refusal,
before the body is read. The body of a piece is never declared as a parameter: the route reads it
as it comes, and no answer of the framework can repeat it.

Part 0 of P9.3: the contract. The refusal of the credential is real; every other call answers
`501 not built yet`, which the API document does not list. Part 2 builds the routes.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from trainsync.core.deps import ClockDep, SessionmakerDep
from trainsync.core.security import token_hash
from trainsync.modules.apple_health.import_repository import import_for_token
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
)
from trainsync.modules.apple_health.models import HealthImport
from trainsync.modules.apple_health.refusals import ImportRefusedError, ImportRoute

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


async def _upload_of(
    request: Request,
    sessionmaker: SessionmakerDep,
    clock: ClockDep,
    bearer: Annotated[HTTPAuthorizationCredentials | None, Security(_import_token)],
) -> HealthImport:
    """The import whose token was sent, if it is the one the path names."""
    import_id = _id_of(request)
    if bearer is None or import_id is None:
        raise _refused()
    async with sessionmaker() as session:
        found = await import_for_token(session, token_hash(bearer.credentials), import_id, clock())
    if found is None:
        raise _refused()
    return found


UploadOf = Annotated[HealthImport, Depends(_upload_of)]


def _refused() -> ImportRefusedError:
    """One answer for every credential that is not this import's."""
    return ImportRefusedError(
        status.HTTP_401_UNAUTHORIZED,
        ImportRefusalOut(code=RefusalCode.CREDENTIAL_REFUSED, detail=CREDENTIAL_REFUSED),
        headers={"WWW-Authenticate": "Bearer"},
    )


def _not_built() -> HTTPException:
    """Stands in for the routes until part 2 of P9.3: no answer of theirs."""
    return HTTPException(status.HTTP_501_NOT_IMPLEMENTED, "not built yet")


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
    raise _not_built()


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
    upload: UploadOf,
    import_id: Annotated[int, Path(examples=[12])],
    offset: Annotated[int, Path(ge=0, examples=[3 * PIECE_BYTES])],
) -> UploadStateOut:
    raise _not_built()
