"""`/v1/me/hevy`: connect Hevy with a personal API key, read the connection, switch the routine
push, disconnect, list and change the exercise links, and make or remove the webhook secret (ADR
0040).

The routes are registered whether Hevy is on or off, so the API document always lists them;
while `HEVY_ENABLED` is false each answers 404, as if it did not exist.
"""

import math
from collections.abc import Callable, Coroutine
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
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
from trainsync.modules.hevy.link_repository import (
    ExerciseNotFoundError,
    HevyExerciseLinkRepository,
    LinkState,
)
from trainsync.modules.hevy.models import HevyStatus
from trainsync.modules.hevy.repository import (
    HevyAccountDiffersError,
    HevyAccountTakenError,
    HevyConnectionRepository,
    HevyDisconnectingError,
)
from trainsync.modules.hevy.routine_repository import HevyRoutineRepository
from trainsync.modules.hevy.schemas import (
    ACCOUNT_DIFFERS,
    ACCOUNT_TAKEN,
    DISCONNECTING,
    EXERCISE_NOT_FOUND,
    INVALID_KEY,
    INVALID_REQUEST,
    LINK_NOT_FOUND,
    NOT_CONNECTED,
    UNAVAILABLE,
    HevyConnectionOut,
    HevyDisconnectOut,
    HevyExerciseLinkIn,
    HevyExerciseLinkOut,
    HevyExerciseLinkPage,
    HevyKeyIn,
    HevyPushIn,
    HevyWebhookSecretOut,
)
from trainsync.modules.hevy.webhook_secret import (
    WEBHOOK_PATH,
    header_value,
    new_secret,
    secret_hash,
)

log = get_logger(__name__)

KEY_MAX_LENGTH = 256
# A page of exercise links: several hundred per user (Hevy's library has 451 built-in templates).
LINKS_PAGE_DEFAULT = 100
LINKS_PAGE_MAX = 500
# Longer than any Hevy template id (8 characters, or a 36-character UUID); also the cursor's cap,
# since the cursor is the last template id of the page before.
TEMPLATE_ID_MAX_LENGTH = 64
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
        "Checks the key with Hevy (`GET /v1/user/info`), then stores it encrypted, queues the "
        "first import of your workouts unless it has finished, queues a sync of your Hevy "
        "exercise templates into exercise links, queues a read of your Hevy body "
        "measurements, and queues the routine push while it is on (`PATCH /v1/me/hevy`). "
        "Saving a new key for the same Hevy account "
        "keeps your data, your links and the sync state, and an `invalid` connection is `active` "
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
            connections = HevyConnectionRepository(session, user_id)
            saved, created = await connections.connect(
                account.id, account.username, cipher.encrypt(key.get_secret_value()), clock()
            )
            links = await HevyExerciseLinkRepository(session, user_id).counts()
            # The key's upsert leaves `webhook_secret_hash` alone: a new key keeps the secret.
            secret_set = await connections.webhook_secret_set()
            routines = await HevyRoutineRepository(session, user_id).counts()
    except HevyAccountTakenError:
        raise _refused(user_id, status.HTTP_409_CONFLICT, ACCOUNT_TAKEN) from None
    except HevyAccountDiffersError:
        raise _refused(user_id, status.HTTP_409_CONFLICT, ACCOUNT_DIFFERS) from None
    except HevyDisconnectingError:
        raise _refused(user_id, status.HTTP_409_CONFLICT, DISCONNECTING) from None
    # The first import until it has finished (P9.14); its job id keeps one in the queue.
    enqueued = saved.backfill_finished_at is None and await queue.enqueue_hevy_backfill(user_id)
    # The template sync every time: a sync that paused on a refused key resumes (P9.13, A13).
    templates = await queue.enqueue_hevy_sync_templates(user_id)
    # The body read every time: a read that paused on a refused key resumes (P9.16).
    body_read = await queue.enqueue_hevy_sync_body(user_id)
    if saved.push_routines:
        # A push that paused on a refused key resumes with the new one (P9.17, A14).
        pushed = await queue.enqueue_hevy_push_routines(user_id)
        log.info("hevy_push_queued", user_id=user_id, path="connect", push_enqueued=pushed)
    log.info(
        "hevy_connected",
        user_id=user_id,
        created=created,
        backfill_enqueued=enqueued,
        templates_enqueued=templates,
        body_enqueued=body_read,
    )
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return HevyConnectionOut.of(saved, links, secret_set, routines)


@router.get(
    "",
    summary="My Hevy connection",
    description=(
        "The connection's status, the last sync, the import progress, how your Hevy exercise "
        "templates are linked, whether a webhook secret is set, and whether your program is sent "
        "to Hevy as routines, with their counts; never the key or the secret."
    ),
    response_model=HevyConnectionOut,
)
async def connection(principal: CurrentUser, sessionmaker: SessionmakerDep) -> HevyConnectionOut:
    async with sessionmaker() as session:
        connections = HevyConnectionRepository(session, principal.user_id)
        found = await connections.get()
        if found is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_CONNECTED)
        links = await HevyExerciseLinkRepository(session, principal.user_id).counts()
        secret_set = await connections.webhook_secret_set()
        routines = await HevyRoutineRepository(session, principal.user_id).counts()
    return HevyConnectionOut.of(found, links, secret_set, routines)


@router.patch(
    "",
    summary="Switch the routine push to Hevy",
    description=(
        "`true` sends your active program to Hevy as routines, in the background: one folder "
        "named after the program and one routine per program day, with its rep ranges and the "
        "weights trainsync suggests, written again when the program or a suggestion changes. "
        "Edits made to these routines in the Hevy app are overwritten at the next change. "
        "Sending `true` again queues the push again; it writes only what changed. `false` stops "
        "sending: nothing is deleted in your Hevy account, and a workout logged from a routine "
        "sent before still counts as its program day. Allowed while the connection is "
        "`invalid`: the push then waits for a new key."
    ),
    response_model=HevyConnectionOut,
    responses={
        200: {"description": "The connection, with the switch as it is now"},
        409: error("Your connection is being removed (`hevy_disconnecting`)", DISCONNECTING),
        422: error(
            'The body is not `{"push_routines": true}` or `{"push_routines": false}` '
            "(`invalid_request`); the answer never repeats what was sent",
            INVALID_REQUEST,
        ),
    },
)
async def switch_push(
    body: HevyPushIn,
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    queue: JobQueueDep,
) -> HevyConnectionOut:
    user_id = principal.user_id
    async with sessionmaker.begin() as session:
        connections = HevyConnectionRepository(session, user_id)
        saved = await connections.set_push_routines(body.push_routines)
        if saved is None:  # nothing was written
            if await connections.get() is None:
                raise _push_refused(user_id, status.HTTP_404_NOT_FOUND, NOT_CONNECTED)
            raise _push_refused(user_id, status.HTTP_409_CONFLICT, DISCONNECTING)
        links = await HevyExerciseLinkRepository(session, user_id).counts()
        secret_set = await connections.webhook_secret_set()
        routines = await HevyRoutineRepository(session, user_id).counts()
    # After the commit, so the push reads the switch on. `false` queues nothing: the mapping
    # stays, so switching on again writes only what changed.
    enqueued = body.push_routines and await queue.enqueue_hevy_push_routines(user_id)
    log.info(
        "hevy_push_routines_set",
        user_id=user_id,
        push_routines=body.push_routines,
        push_enqueued=enqueued,
    )
    return HevyConnectionOut.of(saved, links, secret_set, routines)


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


@router.post(
    "/webhook-secret",
    summary="Make a new Hevy webhook secret",
    description=(
        "Makes a new secret for Hevy's webhook (32 random bytes) and answers, once, the URL and "
        "the `Authorization` header value to paste into the webhook form on Hevy's site. Only "
        "the secret's SHA-256 is stored, so it cannot be shown again: ask for a new one if it is "
        "lost. Every call replaces the secret before it, which stops working at once."
    ),
    status_code=status.HTTP_201_CREATED,
    response_model=HevyWebhookSecretOut,
    responses={
        201: {
            "description": "The new secret, shown once",
            "headers": {
                "Cache-Control": {
                    "description": "`no-store`: the answer holds a secret",
                    "schema": {"type": "string"},
                }
            },
        },
        409: error("Your connection is being removed (`hevy_disconnecting`)", DISCONNECTING),
    },
)
async def create_webhook_secret(
    principal: CurrentUser,
    response: Response,
    sessionmaker: SessionmakerDep,
    settings: SettingsDep,
) -> HevyWebhookSecretOut:
    user_id = principal.user_id
    secret = new_secret()
    async with sessionmaker.begin() as session:
        connections = HevyConnectionRepository(session, user_id)
        rotated = await connections.set_webhook_secret(secret_hash(secret))
        found = await connections.get() if rotated is None else None
    if rotated is None:
        if found is None:
            raise _secret_refused(user_id, status.HTTP_404_NOT_FOUND, NOT_CONNECTED)
        raise _secret_refused(user_id, status.HTTP_409_CONFLICT, DISCONNECTING)
    # The answer holds the secret: no cache keeps it.
    response.headers["Cache-Control"] = "no-store"
    log.info("hevy_webhook_secret_created", user_id=user_id, rotated=rotated)
    return HevyWebhookSecretOut(
        url=f"{settings.public_api_base_url}{WEBHOOK_PATH}", authorization=header_value(secret)
    )


@router.delete(
    "/webhook-secret",
    summary="Remove my Hevy webhook secret",
    description=(
        "Removes the webhook secret: Hevy's next delivery with it is refused. Answers the same "
        "when none is set, and while your connection is being removed (the secret went with the "
        "key). Remove the webhook on Hevy's site too."
    ),
    status_code=status.HTTP_204_NO_CONTENT,
    responses={204: {"description": "No webhook secret is set now"}},
)
async def remove_webhook_secret(principal: CurrentUser, sessionmaker: SessionmakerDep) -> Response:
    user_id = principal.user_id
    async with sessionmaker.begin() as session:
        connections = HevyConnectionRepository(session, user_id)
        if await connections.get() is None:
            raise _secret_refused(user_id, status.HTTP_404_NOT_FOUND, NOT_CONNECTED)
        removed = await connections.clear_webhook_secret()
    log.info("hevy_webhook_secret_removed", user_id=user_id, removed=removed)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/exercises",
    summary="My Hevy exercise links",
    description=(
        "Each of your Hevy exercise templates and the trainsync exercise it stands for, ordered "
        "by Hevy's template id and keyset-paginated: pass `next_cursor` back as `cursor`. "
        "`state`: `all`; `created`, the exercises the sync made for your own templates; "
        "`untracked`, no trainsync exercise and none to come; `pending`, made when a workout "
        "first uses the template. Answers while the connection is `disconnecting` too, until the "
        "worker has removed the links."
    ),
    response_model=HevyExerciseLinkPage,
    responses={
        422: error(
            "`state` is not one of `all`, `created`, `untracked`, `pending`, `limit` is not 1 to "
            "500, or `cursor` is longer than 64 characters (`invalid_request`)",
            INVALID_REQUEST,
        ),
    },
)
async def exercise_links(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    state: Annotated[LinkState, Query(description="Which links to list")] = "all",
    limit: Annotated[int, Query(ge=1, le=LINKS_PAGE_MAX)] = LINKS_PAGE_DEFAULT,
    cursor: Annotated[
        str | None,
        Query(max_length=TEMPLATE_ID_MAX_LENGTH, description="`next_cursor` of the previous page"),
    ] = None,
) -> HevyExerciseLinkPage:
    async with sessionmaker() as session:
        if await HevyConnectionRepository(session, principal.user_id).get() is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_CONNECTED)
        items, next_cursor = await HevyExerciseLinkRepository(session, principal.user_id).page(
            state, limit, cursor
        )
    return HevyExerciseLinkPage(
        items=[HevyExerciseLinkOut.of(item) for item in items], next_cursor=next_cursor
    )


@router.put(
    "/exercises/{template_id}",
    summary="Link a Hevy exercise to a trainsync exercise",
    description=(
        "Links one of your Hevy exercise templates to a built-in exercise or one of your own, or "
        'marks it "not tracked" with `null`. The link\'s `origin` becomes `manual`, and later '
        "syncs keep your choice. Your Hevy workouts with this template are then projected again "
        "in the background. Sending the same exercise again answers the same."
    ),
    response_model=HevyExerciseLinkOut,
    responses={
        200: {"description": "The link as it is now"},
        400: error(
            "The exercise is neither a built-in exercise nor one of yours (`exercise_not_found`)",
            EXERCISE_NOT_FOUND,
        ),
        404: error(
            "Hevy is off on this server (`Not Found`), you have no Hevy connection "
            "(`hevy_not_connected`), or you have no link for this template id "
            "(`hevy_link_not_found`)",
            LINK_NOT_FOUND,
        ),
        409: error(
            "Your connection is being removed (`hevy_disconnecting`)",
            DISCONNECTING,
        ),
        422: error(
            'The body is not `{"exercise_id": <integer or null>}`, or the template id is longer '
            "than 64 characters (`invalid_request`); the answer never repeats what was sent",
            INVALID_REQUEST,
        ),
    },
)
async def relink_exercise(
    template_id: Annotated[
        str,
        Path(
            max_length=TEMPLATE_ID_MAX_LENGTH,
            description="Hevy's template id, as the link list has it",
            examples=["79D0BB3A"],
        ),
    ],
    body: HevyExerciseLinkIn,
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    queue: JobQueueDep,
    clock: ClockDep,
) -> HevyExerciseLinkOut:
    user_id = principal.user_id
    async with sessionmaker.begin() as session:
        connections = HevyConnectionRepository(session, user_id)
        # Held until the commit, so a disconnect cannot remove the link while it changes.
        if not await connections.lock_live():
            if await connections.get() is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_CONNECTED)
            raise _relink_refused(user_id, status.HTTP_409_CONFLICT, DISCONNECTING)
        links = HevyExerciseLinkRepository(session, user_id)
        try:
            link = await links.relink(template_id, body.exercise_id, clock())
        except ExerciseNotFoundError:
            raise _relink_refused(
                user_id, status.HTTP_400_BAD_REQUEST, EXERCISE_NOT_FOUND
            ) from None
        if link is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, LINK_NOT_FOUND)
    # After the commit, so the re-projection reads the new link (P9.14). Every change has its own
    # job: the link's new `updated_at` is in the job id.
    enqueued = await queue.enqueue_hevy_reproject(user_id, template_id, link.updated_at)
    log.info(
        "hevy_exercise_relinked",
        user_id=user_id,
        hevy_template_id=template_id,
        exercise_id=link.exercise_id,
        reproject_enqueued=enqueued,
    )
    return HevyExerciseLinkOut.of(link)


def _push_refused(user_id: int, status_code: int, outcome: str) -> HTTPException:
    """A refused switch of the routine push: no connection, or one being removed (an `info`
    line)."""
    log.info("hevy_push_routines_refused", user_id=user_id, status=status_code, outcome=outcome)
    return HTTPException(status_code, outcome)


def _secret_refused(user_id: int, status_code: int, outcome: str) -> HTTPException:
    """A refused webhook secret route: no connection, or one being removed (an `info` line)."""
    log.info("hevy_webhook_secret_refused", user_id=user_id, status=status_code, outcome=outcome)
    return HTTPException(status_code, outcome)


def _relink_refused(user_id: int, status_code: int, outcome: str) -> HTTPException:
    """A refused re-link: the caller's request cannot be done (an `info` line)."""
    log.info("hevy_exercise_relink_refused", user_id=user_id, status=status_code, outcome=outcome)
    return HTTPException(status_code, outcome)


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
