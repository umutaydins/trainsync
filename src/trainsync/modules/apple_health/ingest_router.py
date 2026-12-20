"""`POST /v1/health/ingest`: the Health samples a user's iOS Shortcut sends (P9.2, ADR 0049).

The token of `POST /v1/me/apple-health/token` is the credential, and the only one: a scheme of its
own in the API document, beside the session token and the API key of every other route. The body is
never declared as a parameter, so that no answer of the framework can repeat a line: a line names
the device, and that name can hold a person's.

The credential is checked first, then the limit, then the body, which is read with no transaction
open. One transaction then writes, and looks at the token again: nothing is stored for one that was
replaced or removed while its request was arriving.
"""

import json
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.deps import ClockDep, RedisDep, SessionmakerDep
from trainsync.core.errors import error
from trainsync.core.logging import get_logger
from trainsync.core.security import token_hash
from trainsync.modules.apple_health.limits import seconds_to_wait
from trainsync.modules.apple_health.lines import LinesRead, lines_of, read_lines
from trainsync.modules.apple_health.repository import (
    HealthTokenRepository,
    hold_user,
    user_for_health_token,
)
from trainsync.modules.apple_health.schemas import (
    CREDENTIAL_REFUSED,
    DICTIONARIES,
    INGEST_BODY_EXAMPLE,
    INGEST_PATH,
    LINE_FORM,
    MAX_BYTES,
    MAX_LINES,
    NO_LINE_USED_EXAMPLE,
    NO_TEXT,
    NOT_JSON,
    NOT_STORED,
    REQUESTS_PER_HOUR,
    TOO_LARGE,
    TOO_MANY_REQUESTS,
    HealthIngestIn,
    IngestOut,
    no_line_used,
)
from trainsync.modules.body.models import MeasurementSource, TotalSource
from trainsync.modules.body.repository import BodyMeasurementRepository
from trainsync.modules.body.totals import DailyTotalRepository

log = get_logger(__name__)

_health_token = HTTPBearer(
    scheme_name="HealthIngestToken",
    auto_error=False,
    description=(
        f"The token of `POST /v1/me/apple-health/token`, which opens `POST {INGEST_PATH}` alone."
    ),
)

router = APIRouter(prefix=INGEST_PATH, tags=["me"])


@router.post(
    "",
    summary="Send Apple Health samples",
    description=(
        "Your iOS Shortcut sends the last days of your Health samples here, with the token of "
        "`POST /v1/me/apple-health/token` as `Authorization: Bearer …`. No session token and no "
        "API key opens this route, and the token opens no other.\n\n"
        f"`samples` holds one line of text per sample, `{LINE_FORM}`; blank lines are skipped, and "
        "the source may be missing.\n\n"
        "- **Kind**, in upper or lower case: `weight` or `body mass`, `body fat percentage`, "
        "`lean body mass`, `height`, `resting heart rate`, and with one value per day `steps` and "
        "`active energy` or `active calories`.\n"
        "- **Value**: a plain number with a point or a comma. One that can be read as thousands "
        "and as decimals is refused. A body fat up to 1 is read as a share: 0.221 is 22.1 %.\n"
        "- **Unit**: kg, lb or st; cm, m, in or ft; kcal or kJ. It is not read for a body fat, a "
        "heart rate and steps, which have one unit each.\n"
        "- **Start date**: year, month and day with hyphens, then the time and its offset, in ISO "
        "8601: `2026-10-18T07:42:10+03:00`. A day's total takes the day alone too: `2026-10-18`. "
        "No other form of a date is read.\n\n"
        "A line that cannot be used is left out and the others are stored; `problems` has each "
        "kind of problem with its first line. A day's total of 0 is left out without one. A sample "
        "that trainsync has is not stored again. Of two totals of one kind and day the higher "
        "stays if they came in separate requests; different ones in a single request are all "
        "refused. So the same lines can be sent any number of times. No answer repeats what a line "
        "held."
    ),
    response_model=IngestOut,
    responses={
        200: {
            "description": (
                "What came of each line. Also for an empty `samples` and for totals of 0 alone"
            )
        },
        400: {
            "description": (
                "The body is not JSON, its `samples` is missing or holds something that is not "
                "text, or it holds dictionaries there"
            ),
            "content": {
                "application/json": {
                    "examples": {
                        "not JSON": {"value": {"detail": NOT_JSON}},
                        "no text": {"value": {"detail": NO_TEXT}},
                        "dictionaries": {"value": {"detail": DICTIONARIES}},
                    }
                }
            },
        },
        401: error(
            "No health token, or not a valid one: none, malformed, unknown, replaced or removed; "
            "or a session token or an API key. The same answer for each, before the body is read; "
            "a token that is replaced or removed while the request arrives gets it after that",
            CREDENTIAL_REFUSED,
        ),
        413: error(f"More than {MAX_LINES:,} lines or {MAX_BYTES:,} bytes", TOO_LARGE),
        422: error(
            "There are lines, none of them could be used, and they are not all totals of 0: how "
            "many came, and the first problem with its line. Nothing was stored",
            NO_LINE_USED_EXAMPLE,
        ),
        429: {
            **error(
                f"More than {REQUESTS_PER_HOUR} requests of yours in this clock hour",
                TOO_MANY_REQUESTS,
            ),
            "headers": {
                "Retry-After": {
                    "description": "Seconds until the next clock hour",
                    "schema": {"type": "integer"},
                }
            },
        },
        503: error("The database did not take the samples; nothing was stored", NOT_STORED),
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": HealthIngestIn.model_json_schema(),
                    "example": INGEST_BODY_EXAMPLE,
                }
            },
        }
    },
)
async def ingest(
    request: Request,
    sessionmaker: SessionmakerDep,
    redis: RedisDep,
    clock: ClockDep,
    bearer: Annotated[HTTPAuthorizationCredentials | None, Security(_health_token)],
) -> IngestOut:
    user_id, credential = await _identified(sessionmaker, bearer)
    arrived_at = clock()
    await _counted(redis, user_id, arrived_at)
    try:
        lines = _lines(await _body(request))
        read = _usable(read_lines(lines, arrived_at), len(lines))
    except UnusableBodyError as unusable:
        # The phone reached trainsync, so the time of its request is stored all the same.
        await _store(sessionmaker, user_id, credential, None, arrived_at)
        _log_refused(user_id, unusable.status)
        raise HTTPException(unusable.status, unusable.text) from None
    inserted, updated = await _store(sessionmaker, user_id, credential, read, arrived_at)

    out = IngestOut(
        inserted=inserted,
        updated=updated,
        duplicate=sum(read.by_kind.values()) - inserted - updated,
        ignored=read.ignored,
        refused=read.refused,
        by_kind=read.by_kind,
        problems=read.problems,
    )
    log.info(
        "health_ingest",
        user_id=user_id,
        status=status.HTTP_200_OK,
        lines=len(lines),
        inserted=out.inserted,
        updated=out.updated,
        duplicate=out.duplicate,
        ignored=out.ignored,
        refused=out.refused,
        problems=[problem.code.value for problem in out.problems],
    )
    return out


class UnusableBodyError(Exception):
    """A body that is refused whole: the answer's status and text, which hold nothing of it."""

    def __init__(self, status: int, text: str) -> None:
        super().__init__(text)
        self.status = status
        self.text = text


async def _identified(
    sessionmaker: async_sessionmaker[AsyncSession], bearer: HTTPAuthorizationCredentials | None
) -> tuple[int, bytes]:
    """Whose token was sent, and its SHA-256."""
    if bearer is None:
        raise _unauthorized("no_credential")
    credential = token_hash(bearer.credentials)
    async with sessionmaker() as session:
        user_id = await user_for_health_token(session, credential)
    if user_id is None:
        raise _unauthorized("unknown_credential")
    return user_id, credential


async def _counted(redis: Redis, user_id: int, arrived_at: datetime) -> None:
    wait = await seconds_to_wait(redis, user_id, arrived_at)
    if wait is not None:
        _log_refused(user_id, status.HTTP_429_TOO_MANY_REQUESTS)
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            TOO_MANY_REQUESTS,
            headers={"Retry-After": str(wait)},
        )


def _unauthorized(reason: str) -> HTTPException:
    """One answer for no, a malformed, an unknown, a replaced and a removed token."""
    log.warning("health_ingest_refused", reason=reason, status=status.HTTP_401_UNAUTHORIZED)
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED, CREDENTIAL_REFUSED, headers={"WWW-Authenticate": "Bearer"}
    )


def _log_refused(user_id: int, status_code: int) -> None:
    log.info("health_ingest_refused", user_id=user_id, status=status_code)


async def _body(request: Request) -> bytes:
    """The body, read on only up to the bound, whatever its Content-Length says."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BYTES:
            raise UnusableBodyError(status.HTTP_413_CONTENT_TOO_LARGE, TOO_LARGE)
    return bytes(body)


def _lines(body: bytes) -> list[str]:
    """The lines of the field `samples`, without the blank ones. Read by hand and not by
    `HealthIngestIn`, which the API document shows: the answer names the kind of mistake, and
    half a surrogate pair in a name is the line reader's to leave out."""
    try:
        sent = json.loads(body)
    except (ValueError, RecursionError):
        raise UnusableBodyError(status.HTTP_400_BAD_REQUEST, NOT_JSON) from None
    samples = sent.get("samples") if isinstance(sent, dict) else None
    items = samples if isinstance(samples, list) else [samples]
    if any(isinstance(item, dict) for item in items):
        raise UnusableBodyError(status.HTTP_400_BAD_REQUEST, DICTIONARIES)
    texts = [item for item in items if isinstance(item, str)]
    if len(texts) < len(items):
        raise UnusableBodyError(status.HTTP_400_BAD_REQUEST, NO_TEXT)
    lines = lines_of(texts)
    if len(lines) > MAX_LINES:
        raise UnusableBodyError(status.HTTP_413_CONTENT_TOO_LARGE, TOO_LARGE)
    return lines


def _usable(read: LinesRead, sent: int) -> LinesRead:
    """`read`, unless lines came and none could be used: a `200` with zeros would read like
    success. Totals of 0 alone are no mistake and have no problem."""
    if sent and not read.by_kind and read.problems:
        first = read.problems[0]
        raise UnusableBodyError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            no_line_used(sent, first.line or 0, first.text),
        )
    return read


async def _store(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    credential: bytes,
    read: LinesRead | None,
    arrived_at: datetime,
) -> tuple[int, int]:
    """What was read, if anything, and the time of the request, in one transaction: how many
    samples and totals were inserted, and how many totals updated."""
    inserted = updated = 0
    try:
        async with sessionmaker.begin() as session:
            # First, and held to the end: see `repository.py`. Then the user's row, which an
            # import of an export holds while it writes the same samples (P9.3).
            if await user_for_health_token(session, credential, lock=True) is None:
                raise _unauthorized("unknown_credential")
            if not await hold_user(session, user_id):
                raise _unauthorized("unknown_credential")
            if read is not None:
                samples = BodyMeasurementRepository(session, user_id)
                inserted = await samples.put_samples(read.samples, MeasurementSource.APPLE_HEALTH)
                totals = await DailyTotalRepository(session, user_id).put(
                    read.totals, TotalSource.APPLE_HEALTH, arrived_at
                )
                inserted, updated = inserted + totals.inserted, totals.updated
            await HealthTokenRepository(session, user_id).store_request(
                arrived_at, brought_data=read is not None and bool(read.by_kind)
            )
    except (SQLAlchemyError, OSError) as failure:  # an OSError: no connection could be made
        # The type alone: the text of a refused statement holds the samples.
        log.error("health_ingest_failed", user_id=user_id, error=type(failure).__name__)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, NOT_STORED) from None
    return inserted, updated
