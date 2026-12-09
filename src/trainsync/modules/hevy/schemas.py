"""`/v1/me/hevy` bodies and the codes its errors answer with.

No model here has a field that could hold the API key in an answer: the key is only ever
received (`HevyKeyIn`), and it is a `SecretStr`, so a repr of the body never shows it.
"""

from datetime import datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from trainsync.modules.hevy.models import HevyConnection, HevyStatus

# The `detail` of every error of `/v1/me/hevy`: fixed codes, which the web maps to its messages.
INVALID_KEY = "invalid_key"
INVALID_REQUEST = "invalid_request"
NOT_CONNECTED = "hevy_not_connected"
ACCOUNT_TAKEN = "hevy_account_taken"
ACCOUNT_DIFFERS = "hevy_account_differs"
DISCONNECTING = "hevy_disconnecting"
UNAVAILABLE = "hevy_unavailable"

# FastAPI leaves null values out of the API document, so the example shows the timestamps.
CONNECTION_EXAMPLE: dict[str, Any] = {
    "username": "lifter_1",
    "status": "active",
    "connected_at": "2026-12-09T08:00:00Z",
    "last_synced_at": "2026-12-09T08:15:00Z",
    "last_webhook_at": None,
    "last_error": None,
    "backfill_started_at": "2026-12-09T08:00:02Z",
    "backfill_finished_at": "2026-12-09T08:04:30Z",
}


class HevyKeyIn(BaseModel):
    """Your Hevy API key."""

    # No length or pattern rule here: FastAPI's answer to a refused field repeats its value, so
    # the route checks the key's shape itself.
    model_config = ConfigDict(json_schema_extra={"examples": [{"api_key": "your-hevy-api-key"}]})

    api_key: SecretStr = Field(
        description=(
            "Your personal Hevy API key (needs Hevy Pro). Surrounding white space is ignored. "
            "Stored encrypted and never shown again."
        )
    )


class HevyConnectionOut(BaseModel):
    """The connection's state. Never the key or a part of it."""

    model_config = ConfigDict(json_schema_extra={"examples": [CONNECTION_EXAMPLE]})

    username: str | None = Field(description="The Hevy username, when Hevy sent one")
    status: HevyStatus = Field(
        description=(
            "`active`; `invalid` once Hevy refused the stored key (save a new one); "
            "`disconnecting` until the worker has removed your Hevy data"
        )
    )
    connected_at: datetime
    last_synced_at: datetime | None
    last_webhook_at: datetime | None
    last_error: str | None = Field(description="A fixed code, such as `invalid_key`")
    backfill_started_at: datetime | None = Field(description="When the first import started")
    backfill_finished_at: datetime | None = Field(description="When the first import finished")

    @classmethod
    def of(cls, connection: HevyConnection) -> Self:
        return cls(
            username=connection.username,
            status=HevyStatus(connection.status),
            connected_at=connection.connected_at,
            last_synced_at=connection.last_synced_at,
            last_webhook_at=connection.last_webhook_at,
            last_error=connection.last_error,
            backfill_started_at=connection.backfill_started_at,
            backfill_finished_at=connection.backfill_finished_at,
        )


class HevyDisconnectOut(BaseModel):
    """`DELETE` answers at once; the worker removes the rest."""

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"status": "disconnecting", "deleted_at_hevy": False}]}
    )

    status: Literal["disconnecting"] = Field(
        description="The key is deleted; your Hevy data here follows shortly"
    )
    deleted_at_hevy: Literal[False] = Field(
        description="Nothing is deleted in your Hevy account: routines sent there stay"
    )
