"""`/v1/me/apple-health`: read, make or replace, and remove my health token (P9.2, ADR 0049).

The contracts: each route refuses a caller who is not signed in and answers `501` to the others.
"""

from fastapi import APIRouter, HTTPException, Response, status

from trainsync.core.errors import UNAUTHORIZED
from trainsync.modules.apple_health.schemas import INGEST_PATH, AppleHealthOut, HealthTokenOut
from trainsync.modules.auth.dependencies import CurrentUser

router = APIRouter(prefix="/v1/me/apple-health", tags=["me"], responses=UNAUTHORIZED)


def not_built() -> HTTPException:
    """Stands in for a route whose part of P9.2 is still to come: no answer of its own."""
    return HTTPException(status.HTTP_501_NOT_IMPLEMENTED, "not built yet")


@router.get(
    "",
    summary="My Apple Health connection",
    description=(
        "Where your iOS Shortcut sends your Health samples, whether you have a health token, and "
        "when a request with it last arrived and last brought data; never the token itself."
    ),
    response_model=AppleHealthOut,
)
async def connection(principal: CurrentUser) -> AppleHealthOut:
    raise not_built()


@router.post(
    "/token",
    summary="Make a new health token",
    description=(
        "Makes a token for your iOS Shortcut (32 random bytes) and answers, once, the address and "
        f"the `Authorization` header value to put into it. The token opens `POST {INGEST_PATH}` "
        "and no other route. Only its SHA-256 is stored, so it cannot be shown again: make a new "
        "one if it is lost. Every call replaces the token before it, which stops working at once, "
        "and the two times of `GET /v1/me/apple-health` start anew."
    ),
    status_code=status.HTTP_201_CREATED,
    response_model=HealthTokenOut,
    responses={
        201: {
            "description": "The new token, shown once",
            "headers": {
                "Cache-Control": {
                    "description": "`no-store`: the answer holds a secret",
                    "schema": {"type": "string"},
                }
            },
        }
    },
)
async def create_token(principal: CurrentUser) -> HealthTokenOut:
    raise not_built()


@router.delete(
    "/token",
    summary="Remove my health token",
    description=(
        "Removes the token: the next request of your Shortcut is refused. The samples and totals "
        "stored so far stay. Answers the same when no token is set."
    ),
    status_code=status.HTTP_204_NO_CONTENT,
    responses={204: {"description": "No health token is set now"}},
)
async def remove_token(principal: CurrentUser) -> Response:
    raise not_built()
