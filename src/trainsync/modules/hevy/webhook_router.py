"""`POST /webhooks/hevy`: Hevy's webhook delivery, validated, stored once and queued (P9.15,
ADR 0040, "Webhook").

The handler only validates, persists and enqueues; it never calls Hevy. Hevy wants `200` (no other
2xx) within 5 s, and the worker fetches the workout. The `Authorization` value is the credential:
its SHA-256 finds the user, so it is read from the request's headers and never declared as a
parameter that a FastAPI answer could repeat. Registered whether Hevy is on or off, so the API
document lists it; while `HEVY_ENABLED` is false it answers 404, as if it did not exist.
"""

import hashlib
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import ValidationError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.core.deps import JobQueueDep, SessionmakerDep
from trainsync.core.errors import error
from trainsync.core.logging import get_logger
from trainsync.core.metrics import HEVY_WEBHOOK_ASPECT, WEBHOOK_EVENTS
from trainsync.modules.hevy.repository import user_for_webhook_secret
from trainsync.modules.hevy.router import require_hevy_enabled
from trainsync.modules.hevy.schemas import (
    WEBHOOK_BODY_EXAMPLE,
    WEBHOOK_INVALID,
    WEBHOOK_SECRET_EXAMPLE,
    WEBHOOK_UNAUTHORIZED,
    HevyWebhookAck,
    HevyWebhookIn,
)
from trainsync.modules.hevy.webhook_secret import WEBHOOK_PATH, presented_secret, secret_hash
from trainsync.modules.sync.models import WebhookEvent, WebhookSource

log = get_logger(__name__)

# The longest body read; a longer one is refused without reading on (Hevy's is about 50 bytes).
BODY_MAX_BYTES = 1024

router = APIRouter(
    prefix=WEBHOOK_PATH, tags=["webhooks"], dependencies=[Depends(require_hevy_enabled)]
)


@router.post(
    "",
    summary="Receive a Hevy webhook delivery",
    description=(
        "Hevy calls this when a workout is saved in the Hevy account the webhook belongs to, "
        'with `Authorization` as `POST /v1/me/hevy/webhook-secret` answered it ("Bearer " and '
        "the secret; the secret alone is taken too) and the body "
        '`{"workoutId": "…"}`. The secret is checked first, then the body (at most 1 KiB, other '
        "keys ignored). The delivery is stored once per user and workout and handed to the "
        "worker, which fetches the workout from Hevy with the user's key. Answers `200` for a "
        "stored delivery and for one stored already, and no other 2xx. No Hevy call happens "
        "here."
    ),
    response_model=HevyWebhookAck,
    responses={
        200: {"description": "Stored and queued (`queued`), or stored already (`duplicate`)"},
        400: error(
            "The body is longer than 1 KiB, not JSON, or has no `workoutId` string of 1 to 64 "
            "visible ASCII characters (`invalid_webhook`)",
            WEBHOOK_INVALID,
        ),
        401: error(
            "No `Authorization` header, or not a secret of a connected user: none, unknown, "
            "replaced or removed (`unauthorized`, the same answer for each)",
            WEBHOOK_UNAUTHORIZED,
        ),
        404: error("Hevy is off on this server", "Not Found"),
    },
    openapi_extra={
        "parameters": [
            {
                "name": "Authorization",
                "in": "header",
                "required": True,
                "description": (
                    "`Bearer <secret>`, as `POST /v1/me/hevy/webhook-secret` answered it; the "
                    "secret alone is taken too"
                ),
                "schema": {"type": "string"},
                "example": WEBHOOK_SECRET_EXAMPLE["authorization"],
            }
        ],
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": HevyWebhookIn.model_json_schema(),
                    "example": WEBHOOK_BODY_EXAMPLE,
                }
            },
        },
    },
)
async def receive_delivery(
    request: Request, sessionmaker: SessionmakerDep, queue: JobQueueDep
) -> HevyWebhookAck:
    # The secret first: a caller without one learns nothing about the body.
    secret = presented_secret(request.headers.get("authorization"))
    user_id = None
    if secret is not None:
        async with sessionmaker() as session:
            user_id = await user_for_webhook_secret(session, secret_hash(secret))
    if user_id is None:
        WEBHOOK_EVENTS.labels(HEVY_WEBHOOK_ASPECT, "refused").inc()
        reason = "no_secret" if secret is None else "unknown_secret"
        log.warning("hevy_webhook_refused", reason=reason, status=status.HTTP_401_UNAUTHORIZED)
        # One answer for no, a malformed, an unknown, a replaced and a removed secret.
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            WEBHOOK_UNAUTHORIZED,
            headers={"WWW-Authenticate": "Bearer"},
        )

    workout_id = await _workout_id(request)
    if workout_id is None:
        WEBHOOK_EVENTS.labels(HEVY_WEBHOOK_ASPECT, "invalid").inc()
        log.info("hevy_webhook_invalid", user_id=user_id, status=status.HTTP_400_BAD_REQUEST)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, WEBHOOK_INVALID)

    async with sessionmaker.begin() as session:
        event_id = await _store(session, user_id, workout_id)
    if event_id is None:
        log.info("hevy_webhook_duplicate", user_id=user_id)
        return _ack("duplicate")
    try:
        await queue.enqueue_webhook_event(event_id)
    except Exception:
        # Stored but not queued: the retry cron sweeps a stale `pending` event (ADR 0008).
        # Answering 500 would not help: Hevy's retry is a duplicate and queues nothing.
        log.exception("hevy_webhook_enqueue_failed", event_id=event_id)
    log.info("hevy_webhook_received", user_id=user_id, event_id=event_id)
    return _ack("queued")


def _ack(outcome: Literal["queued", "duplicate"]) -> HevyWebhookAck:
    WEBHOOK_EVENTS.labels(HEVY_WEBHOOK_ASPECT, outcome).inc()
    return HevyWebhookAck(status=outcome)


async def _workout_id(request: Request) -> str | None:
    """Hevy's workout id from a body of at most `BODY_MAX_BYTES`; `None` for any other body. A
    longer body is not read on."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > BODY_MAX_BYTES:
            return None
    try:
        return HevyWebhookIn.model_validate_json(bytes(body)).workout_id
    except ValidationError:
        return None


def dedup_key(user_id: int, workout_id: str) -> str:
    """One event per user and workout: Hevy's retries of a delivery, and a second delivery of the
    same workout, are one event; the same workout id of another user's account is another."""
    return hashlib.sha256(f"hevy:{user_id}:{workout_id}".encode()).hexdigest()


async def _store(session: AsyncSession, user_id: int, workout_id: str) -> int | None:
    """The event's id; `None` when it is stored already.

    The same one statement as `WebhookEventRepository.insert_new` in `modules/sync`, which this
    module may not import (ADR 0033, ADR 0040 "Webhook"); `sync` keeps every other read and write
    of `webhook_events`."""
    stmt = (
        insert(WebhookEvent)
        .values(
            dedup_key=dedup_key(user_id, workout_id),
            payload={"user_id": user_id, "workout_id": workout_id},
            source=WebhookSource.HEVY.value,
        )
        .on_conflict_do_nothing(index_elements=[WebhookEvent.dedup_key])
        .returning(WebhookEvent.id)
    )
    event_id: int | None = await session.scalar(stmt)
    return event_id
