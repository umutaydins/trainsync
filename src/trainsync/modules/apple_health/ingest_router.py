"""`POST /v1/health/ingest`: the Health samples a user's iOS Shortcut sends (P9.2, ADR 0049).

The token of `POST /v1/me/apple-health/token` is the credential, and the only one: a scheme of its
own in the API document, beside the session token and the API key of every other route. The body is
never declared as a parameter, so that no answer of the framework can repeat a line: a line names
the device, and that name can hold a person's.

The contracts: a caller without a bearer token is refused, and every other one is answered `501`.
"""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from trainsync.core.errors import error
from trainsync.modules.apple_health.router import not_built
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
)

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
        "- **Start date**: ISO 8601 with time and offset; a day's total takes a plain day too.\n\n"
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
                "The body is not JSON, has no text in `samples`, or holds dictionaries there"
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
            "or a session token or an API key. The same answer for each, before the body is read",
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
    bearer: Annotated[HTTPAuthorizationCredentials | None, Security(_health_token)],
) -> IngestOut:
    if bearer is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, CREDENTIAL_REFUSED, headers={"WWW-Authenticate": "Bearer"}
        )
    raise not_built()
