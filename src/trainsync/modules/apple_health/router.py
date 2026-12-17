"""`/v1/me/apple-health`: read, make or replace, and remove my health token (P9.2, ADR 0049)."""

from fastapi import APIRouter, Response, status

from trainsync.core.deps import ClockDep, SessionmakerDep, SettingsDep
from trainsync.core.errors import UNAUTHORIZED
from trainsync.core.logging import get_logger
from trainsync.core.security import new_token, token_hash
from trainsync.core.settings import Settings
from trainsync.modules.apple_health.repository import HealthTokenRepository
from trainsync.modules.apple_health.schemas import INGEST_PATH, AppleHealthOut, HealthTokenOut
from trainsync.modules.auth.dependencies import CurrentUser

log = get_logger(__name__)

router = APIRouter(prefix="/v1/me/apple-health", tags=["me"], responses=UNAUTHORIZED)


def _url(settings: Settings) -> str:
    return f"{settings.public_api_base_url}{INGEST_PATH}"


@router.get(
    "",
    summary="My Apple Health connection",
    description=(
        "Where your iOS Shortcut sends your Health samples, whether you have a health token, and "
        "when a request with it last arrived and last brought data; never the token itself."
    ),
    response_model=AppleHealthOut,
)
async def connection(
    principal: CurrentUser, sessionmaker: SessionmakerDep, settings: SettingsDep
) -> AppleHealthOut:
    async with sessionmaker() as session:
        token = await HealthTokenRepository(session, principal.user_id).get()
    return AppleHealthOut(
        url=_url(settings),
        token_set=token is not None,
        token_created_at=token.created_at if token else None,
        last_request_at=token.last_request_at if token else None,
        last_data_at=token.last_data_at if token else None,
    )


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
async def create_token(
    principal: CurrentUser,
    response: Response,
    sessionmaker: SessionmakerDep,
    settings: SettingsDep,
    clock: ClockDep,
) -> HealthTokenOut:
    user_id = principal.user_id
    token = new_token()
    async with sessionmaker.begin() as session:
        replaced = await HealthTokenRepository(session, user_id).put(token_hash(token), clock())
    # The answer holds the token: no cache keeps it.
    response.headers["Cache-Control"] = "no-store"
    log.info("health_token_created", user_id=user_id, replaced=replaced)
    return HealthTokenOut(url=_url(settings), authorization=f"Bearer {token}")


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
async def remove_token(principal: CurrentUser, sessionmaker: SessionmakerDep) -> Response:
    user_id = principal.user_id
    async with sessionmaker.begin() as session:
        removed = await HealthTokenRepository(session, user_id).remove()
    log.info("health_token_removed", user_id=user_id, removed=removed)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
