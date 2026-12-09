"""`/v1/me/hevy`: connect Hevy with a personal API key, read the connection, disconnect (ADR 0040).

The routes are registered whether Hevy is on or off, so the API document always lists them;
while `HEVY_ENABLED` is false each answers 404, as if it did not exist.
"""

import math
from collections.abc import Callable, Coroutine
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import SecretStr

from trainsync.core.deps import (
    CipherDep,
    ClockDep,
    JobQueueDep,
    SessionmakerDep,
    SettingsDep,
)
from trainsync.core.errors import UNAUTHORIZED, error
from trainsync.core.logging import get_logger
from trainsync.integrations.hevy.errors import (
    HevyCircuitOpen,
    HevyError,
    HevyRateLimited,
    HevyUnauthorized,
    HevyUnavailable,
)
from trainsync.modules.auth.dependencies import CurrentUser
from trainsync.modules.hevy.dependencies import HevyDep
from trainsync.modules.hevy.models import HevyStatus
from trainsync.modules.hevy.repository import (
    HevyAccountDiffersError,
    HevyAccountTakenError,
    HevyConnectionRepository,
    HevyDisconnectingError,
)
from trainsync.modules.hevy.schemas import (
    ACCOUNT_DIFFERS,
    ACCOUNT_TAKEN,
    DISCONNECTING,
    INVALID_KEY,
    INVALID_REQUEST,
    NOT_CONNECTED,
    UNAVAILABLE,
    HevyConnectionOut,
    HevyDisconnectOut,
    HevyKeyIn,
)

log = get_logger(__name__)

KEY_MAX_LENGTH = 256
# Hevy is out of reach for a while (the client's `hevy_call` line or the breaker has said why):
# `info` here. Any other failure is a permanent one that nobody else reports: `error`.
_PASSING = (HevyUnavailable, HevyRateLimited, HevyCircuitOpen)


class HevyRoute(APIRoute):
    """Answers every request that FastAPI refuses for its body or its headers with the fixed
    `422 {"detail": "invalid_request"}`. FastAPI's own answer repeats each refused value, and on
    these routes a refused value can be the user's Hevy API key."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[object, object, Response]]:
        handler = super().get_route_handler()

        async def without_input(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                return JSONResponse(
                    {"detail": INVALID_REQUEST}, status_code=status.HTTP_422_UNPROCESSABLE_CONTENT
                )

        return without_input


def clean_key(raw: SecretStr) -> SecretStr | None:
    """The key without surrounding white space, or `None` unless it is 1 to 256 visible ASCII
    characters: what the `api-key` header can carry. Nothing is guessed about Hevy's format."""
    key = raw.get_secret_value().strip()
    if not 0 < len(key) <= KEY_MAX_LENGTH or not all("!" <= c <= "~" for c in key):
        return None
    return SecretStr(key)


def require_hevy_enabled(settings: SettingsDep) -> None:
    """With `HEVY_ENABLED=false` every route here answers FastAPI's own 404."""
    if not settings.hevy_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")


NOT_FOUND = error(
    "Hevy is off on this server (`Not Found`), or you have no Hevy connection "
    "(`hevy_not_connected`)",
    NOT_CONNECTED,
)
BAD_REQUEST = error(
    "The request could not be read (`invalid_request`); the answer never repeats what was sent",
    INVALID_REQUEST,
)

router = APIRouter(
    prefix="/v1/me/hevy",
    tags=["me"],
    route_class=HevyRoute,
    dependencies=[Depends(require_hevy_enabled)],
    responses={**UNAUTHORIZED, 404: NOT_FOUND, 422: BAD_REQUEST},
)


@router.put(
    "",
    summary="Connect Hevy with my API key",
    description=(
        "Checks the key with Hevy (`GET /v1/user/info`), then stores it encrypted and queues the "
        "first import of your workouts unless it has finished. Saving a new key for the same "
        "Hevy account keeps your data and sync state, and an `invalid` connection is `active` "
        "again. `201` for a new connection, `200` for a new key of the existing one."
    ),
    response_model=HevyConnectionOut,
    responses={
        200: {"description": "The existing connection took the new key"},
        201: {"description": "Connected: a new connection", "model": HevyConnectionOut},
        404: error("Hevy is off on this server", "Not Found"),
        409: error(
            "The Hevy account is connected to another user (`hevy_account_taken`), you are "
            "connected to another Hevy account (`hevy_account_differs`: disconnect first), or "
            "your connection is being removed (`hevy_disconnecting`: try again when it is gone)",
            ACCOUNT_TAKEN,
        ),
        422: error(
            "Hevy refused the key, or it is empty, longer than 256 characters or holds other "
            "than visible ASCII characters (`invalid_key`); or the body is not "
            '`{"api_key": "…"}` (`invalid_request`). The answer never repeats what was sent',
            INVALID_KEY,
        ),
        503: {
            **error(
                "Hevy cannot be reached or refuses more requests just now; nothing was stored. "
                "Try again later",
                UNAVAILABLE,
            ),
            "headers": {
                "Retry-After": {
                    "description": "Seconds to wait, when known",
                    "schema": {"type": "integer"},
                }
            },
        },
    },
)
async def connect(
    body: HevyKeyIn,
    principal: CurrentUser,
    response: Response,
    sessionmaker: SessionmakerDep,
    cipher: CipherDep,
    hevy: HevyDep,
    queue: JobQueueDep,
    clock: ClockDep,
) -> HevyConnectionOut:
    user_id = principal.user_id
    key = clean_key(body.api_key)
    if key is None:
        raise _refused(user_id, status.HTTP_422_UNPROCESSABLE_CONTENT, INVALID_KEY)
    async with sessionmaker() as session:
        existing = await HevyConnectionRepository(session, user_id).get()
    if existing is not None and existing.status == HevyStatus.DISCONNECTING:
        raise _refused(user_id, status.HTTP_409_CONFLICT, DISCONNECTING)
    # No session is open while Hevy answers; a person waits, so the call goes first.
    try:
        account = await hevy.user_info(key, priority="high")
    except HevyUnauthorized:
        raise _refused(user_id, status.HTTP_422_UNPROCESSABLE_CONTENT, INVALID_KEY) from None
    except HevyError as exc:
        raise _unavailable(user_id, exc, clock()) from None
    try:
        async with sessionmaker.begin() as session:
            saved, created = await HevyConnectionRepository(session, user_id).connect(
                account.id, account.username, cipher.encrypt(key.get_secret_value()), clock()
            )
    except HevyAccountTakenError:
        raise _refused(user_id, status.HTTP_409_CONFLICT, ACCOUNT_TAKEN) from None
    except HevyAccountDiffersError:
        raise _refused(user_id, status.HTTP_409_CONFLICT, ACCOUNT_DIFFERS) from None
    except HevyDisconnectingError:
        raise _refused(user_id, status.HTTP_409_CONFLICT, DISCONNECTING) from None
    # The first import until it has finished (P9.14); its job id keeps one in the queue.
    enqueued = saved.backfill_finished_at is None and await queue.enqueue_hevy_backfill(user_id)
    log.info("hevy_connected", user_id=user_id, created=created, backfill_enqueued=enqueued)
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return HevyConnectionOut.of(saved)


@router.get(
    "",
    summary="My Hevy connection",
    description="The connection's status, the last sync and the import progress; never the key.",
    response_model=HevyConnectionOut,
)
async def connection(principal: CurrentUser, sessionmaker: SessionmakerDep) -> HevyConnectionOut:
    async with sessionmaker() as session:
        found = await HevyConnectionRepository(session, principal.user_id).get()
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_CONNECTED)
    return HevyConnectionOut.of(found)


@router.delete(
    "",
    summary="Disconnect Hevy",
    description=(
        "Deletes the key at once and marks the connection `disconnecting`; the worker then "
        "deletes your Hevy data here and the connection. Nothing is deleted in your Hevy "
        "account. Asking again while the connection is `disconnecting` answers the same."
    ),
    status_code=status.HTTP_202_ACCEPTED,
    response_model=HevyDisconnectOut,
)
async def disconnect(
    principal: CurrentUser, sessionmaker: SessionmakerDep, queue: JobQueueDep
) -> HevyDisconnectOut:
    user_id = principal.user_id
    async with sessionmaker.begin() as session:
        started = await HevyConnectionRepository(session, user_id).start_disconnect()
    if not started:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_CONNECTED)
    # Again while `disconnecting`: a queued job makes this a no-op, a lost one is queued again.
    enqueued = await queue.enqueue_hevy_disconnect(user_id)
    log.info("hevy_disconnect_requested", user_id=user_id, disconnect_enqueued=enqueued)
    return HevyDisconnectOut(status="disconnecting", deleted_at_hevy=False)


def _refused(user_id: int, status_code: int, outcome: str) -> HTTPException:
    """A refused connect: what the caller sent cannot be connected (an `info` line)."""
    log.info("hevy_connect_refused", user_id=user_id, status=status_code, outcome=outcome)
    return HTTPException(status_code, outcome)


def _unavailable(user_id: int, exc: HevyError, now: datetime) -> HTTPException:
    """503 without Hevy's text, with `Retry-After` when the error says when to try again."""
    emit = log.info if isinstance(exc, _PASSING) else log.error
    emit(
        "hevy_connect_failed",
        user_id=user_id,
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
        error=type(exc).__name__,
    )
    headers = None
    if isinstance(exc, HevyRateLimited | HevyCircuitOpen):
        seconds = max(1, math.ceil((exc.retry_at - now).total_seconds()))
        headers = {"Retry-After": str(seconds)}
    return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNAVAILABLE, headers=headers)
