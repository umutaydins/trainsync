"""`/v1/me/hevy` and `/webhooks/hevy` bodies and the codes their errors answer with.

No model here has a field that could hold the API key in an answer: the key is only ever
received (`HevyKeyIn`), and it is a `SecretStr`, so a repr of the body never shows it. The webhook
secret is answered once, by `POST /v1/me/hevy/webhook-secret` (`HevyWebhookSecretOut`), and never
again (P9.15).
"""

from datetime import datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from trainsync.modules.hevy.link_repository import LinkCounts, LinkView
from trainsync.modules.hevy.models import HevyConnection, HevyStatus, LinkOrigin
from trainsync.modules.hevy.routine_repository import RoutineCounts

# The `detail` of every error of `/v1/me/hevy`: fixed codes, which the web maps to its messages.
INVALID_KEY = "invalid_key"
INVALID_REQUEST = "invalid_request"
NOT_CONNECTED = "hevy_not_connected"
ACCOUNT_TAKEN = "hevy_account_taken"
ACCOUNT_DIFFERS = "hevy_account_differs"
DISCONNECTING = "hevy_disconnecting"
UNAVAILABLE = "hevy_unavailable"
LINK_NOT_FOUND = "hevy_link_not_found"
EXERCISE_NOT_FOUND = "exercise_not_found"
# The `detail` of the two errors of `POST /webhooks/hevy` (P9.15): the same body for every refused
# secret, so the answer says nothing about which secrets exist.
WEBHOOK_UNAUTHORIZED = "unauthorized"
WEBHOOK_INVALID = "invalid_webhook"

LINK_COUNTS_EXAMPLE: dict[str, Any] = {"total": 452, "created": 1, "untracked": 74, "pending": 312}
# P9.17: a program of four days pushed, after another program of two days had been pushed before.
ROUTINE_COUNTS_EXAMPLE: dict[str, Any] = {
    "managed": 4,
    "unmanaged": 2,
    "errors": 0,
    "pushed_at": "2026-12-09T18:20:00Z",
}
# FastAPI leaves null values out of the API document, so the example fills every field (P9.15,
# A26): `last_error` is set only while the status is `invalid`, so it is a connection whose key
# Hevy refused after the import had finished and the webhook had been set up.
CONNECTION_EXAMPLE: dict[str, Any] = {
    "username": "lifter_1",
    "status": "invalid",
    "connected_at": "2026-12-09T08:00:00Z",
    "last_synced_at": "2026-12-09T18:15:00Z",
    "last_webhook_at": "2026-12-09T18:02:41Z",
    "last_error": "invalid_key",
    "backfill_started_at": "2026-12-09T08:00:02Z",
    "backfill_finished_at": "2026-12-09T08:04:30Z",
    "exercise_links": LINK_COUNTS_EXAMPLE,
    "webhook_secret_set": True,
    "push_routines": True,
    "routines": ROUTINE_COUNTS_EXAMPLE,
}
# Plainly not a secret: the shape of one (43 URL-safe characters) and nothing more.
WEBHOOK_SECRET_EXAMPLE: dict[str, Any] = {
    "url": "https://trainsync.example.ts.net/webhooks/hevy",
    "authorization": "Bearer EXAMPLE-not-a-real-webhook-value-0000000000",
}
# Hevy's body: the id of a workout saved in the account the webhook belongs to, and no user.
WEBHOOK_BODY_EXAMPLE: dict[str, Any] = {"workoutId": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"}
# The `workoutId` Hevy sends: 1 to 64 visible ASCII characters, no format guessed beyond that.
WORKOUT_ID_MAX_LENGTH = 64
# No example of a link without an exercise: its nulls would be left out, and the example would
# lack two required fields (P9.13 QA, finding 1).
LINK_EXAMPLE: dict[str, Any] = {
    "hevy_template_id": "79D0BB3A",
    "hevy_title": "Bench Press (Barbell)",
    "hevy_type": "weight_reps",
    "origin": "builtin",
    "exercise_id": 20,
    "exercise_name": "Bench Press",
    "updated_at": "2026-12-10T08:00:05Z",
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


class HevyLinkCounts(BaseModel):
    """How your Hevy exercise templates are linked. `GET /v1/me/hevy/exercises` lists them."""

    model_config = ConfigDict(json_schema_extra={"examples": [LINK_COUNTS_EXAMPLE]})

    total: int = Field(description="Every Hevy exercise template of yours that has a link")
    created: int = Field(
        description="Linked to an exercise the sync made for you (`origin` `created`)"
    )
    untracked: int = Field(
        description=(
            "Not tracked: no trainsync exercise and none to come, because the muscle group has "
            'no counterpart here or you chose "not tracked"'
        )
    )
    pending: int = Field(
        description="Built-in templates whose exercise is made when a workout first uses them"
    )

    @classmethod
    def of(cls, counts: LinkCounts) -> Self:
        return cls(
            total=counts.total,
            created=counts.created,
            untracked=counts.untracked,
            pending=counts.pending,
        )


class HevyRoutineCounts(BaseModel):
    """The routines trainsync keeps in your Hevy account, one per day of your active program."""

    model_config = ConfigDict(json_schema_extra={"examples": [ROUTINE_COUNTS_EXAMPLE]})

    managed: int = Field(
        description="Routines trainsync keeps up to date, one per day of your active program"
    )
    unmanaged: int = Field(
        description=(
            "Routines trainsync made in your Hevy account that it no longer updates, after a day "
            "was removed or another program became active; delete them in the Hevy app if you "
            "like"
        )
    )
    errors: int = Field(
        description=(
            "Program days whose last push had a problem: an exercise left out, a routine Hevy "
            "refused, or no exercise to send"
        )
    )
    pushed_at: datetime | None = Field(
        description="The last time a routine was written at Hevy; `null` before the first"
    )

    @classmethod
    def of(cls, counts: RoutineCounts) -> Self:
        return cls(
            managed=counts.managed,
            unmanaged=counts.unmanaged,
            errors=counts.errors,
            pushed_at=counts.pushed_at,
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
    exercise_links: HevyLinkCounts = Field(
        description="Your exercise links; all zero until the first template sync has run"
    )
    webhook_secret_set: bool = Field(
        description=(
            "A webhook secret is set (`POST /v1/me/hevy/webhook-secret`); never the secret. "
            "`last_webhook_at` says when Hevy last reached trainsync with it"
        )
    )
    push_routines: bool = Field(
        description=(
            "Your active program is sent to Hevy as routines; `PATCH /v1/me/hevy` switches it"
        )
    )
    routines: HevyRoutineCounts = Field(
        description="The routines sent to your Hevy account; all zero until the first push"
    )

    @classmethod
    def of(
        cls,
        connection: HevyConnection,
        links: LinkCounts,
        webhook_secret_set: bool,
        routines: RoutineCounts,
    ) -> Self:
        return cls(
            username=connection.username,
            status=HevyStatus(connection.status),
            connected_at=connection.connected_at,
            last_synced_at=connection.last_synced_at,
            last_webhook_at=connection.last_webhook_at,
            last_error=connection.last_error,
            backfill_started_at=connection.backfill_started_at,
            backfill_finished_at=connection.backfill_finished_at,
            exercise_links=HevyLinkCounts.of(links),
            webhook_secret_set=webhook_secret_set,
            push_routines=connection.push_routines,
            routines=HevyRoutineCounts.of(routines),
        )


class HevyPushIn(BaseModel):
    """Whether your active program is sent to Hevy as routines."""

    model_config = ConfigDict(json_schema_extra={"examples": [{"push_routines": True}]})

    # Strict: only JSON `true` or `false`, not `"true"`, `1` or `"yes"`.
    push_routines: bool = Field(
        strict=True,
        description=(
            "Send your active program to Hevy as routines (`true`), or stop sending (`false`). "
            "Routines already sent stay in Hevy"
        ),
    )


class HevyExerciseLinkIn(BaseModel):
    """The trainsync exercise a Hevy template stands for."""

    # Only the example without a null: the API document would show `{"exercise_id": null}` as
    # `{}`, a body this route refuses (P9.13 QA, finding 1). The description says to send null.
    model_config = ConfigDict(json_schema_extra={"examples": [{"exercise_id": 20}]})

    exercise_id: int | None = Field(
        description=(
            'A built-in exercise or one of your own; `null` for "not tracked". Required: '
            "send `null` explicitly"
        )
    )


class HevyExerciseLinkOut(BaseModel):
    """One Hevy exercise template of yours and the trainsync exercise it stands for."""

    model_config = ConfigDict(json_schema_extra={"examples": [LINK_EXAMPLE]})

    hevy_template_id: str = Field(
        description="Hevy's template id: 8 characters for a built-in template, a UUID for yours"
    )
    hevy_title: str = Field(description="The title as your Hevy template list has it")
    hevy_type: str = Field(description="How Hevy counts it, as Hevy sends it, e.g. `weight_reps`")
    origin: LinkOrigin = Field(
        description=(
            "Who decided: `builtin` (trainsync's map of Hevy's library), `created` (the sync made "
            "an exercise for your own template), `untracked` (no counterpart here), `pending` "
            "(the exercise is made when a workout first uses the template), `manual` (you), "
            "`pushed` (trainsync made this template in your Hevy account for one of its "
            "exercises, to send a routine)"
        )
    )
    exercise_id: int | None = Field(description="`null`: no trainsync exercise")
    exercise_name: str | None = Field(description="The exercise's name; `null` without one")
    updated_at: datetime = Field(description="When the link or Hevy's values last changed")

    @classmethod
    def of(cls, link: LinkView) -> Self:
        return cls(
            hevy_template_id=link.hevy_template_id,
            hevy_title=link.hevy_title,
            hevy_type=link.hevy_type,
            origin=link.origin,
            exercise_id=link.exercise_id,
            exercise_name=link.exercise_name,
            updated_at=link.updated_at,
        )


class HevyExerciseLinkPage(BaseModel):
    """One page of your exercise links, ordered by `hevy_template_id`."""

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"items": [LINK_EXAMPLE], "next_cursor": "79D0BB3A"}]}
    )

    items: list[HevyExerciseLinkOut]
    next_cursor: str | None = Field(
        description="Pass as `cursor` for the next page; `null` on the last page"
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


class HevyWebhookSecretOut(BaseModel):
    """What to paste into the webhook form on Hevy's site (P9.15). Shown once: only its SHA-256
    is stored, and a new `POST` replaces it."""

    model_config = ConfigDict(json_schema_extra={"examples": [WEBHOOK_SECRET_EXAMPLE]})

    url: str = Field(description="The webhook URL: `<PUBLIC_API_BASE_URL>/webhooks/hevy`")
    authorization: str = Field(
        description=(
            "The `Authorization` header value: `Bearer ` and the secret (43 characters). Shown "
            "once; ask for a new one if it is lost"
        )
    )


class HevyWebhookIn(BaseModel):
    """What Hevy sends to `POST /webhooks/hevy`: the id of a workout saved in the Hevy account
    whose key the webhook belongs to. Other keys are ignored."""

    model_config = ConfigDict(json_schema_extra={"examples": [WEBHOOK_BODY_EXAMPLE]})

    workout_id: str = Field(
        alias="workoutId",
        min_length=1,
        max_length=WORKOUT_ID_MAX_LENGTH,
        pattern=r"^[!-~]+$",
        description="Hevy's workout id: 1 to 64 visible ASCII characters",
    )


class HevyWebhookAck(BaseModel):
    """`POST /webhooks/hevy` answers `200` with this, and with no other 2xx (Hevy's rule)."""

    model_config = ConfigDict(json_schema_extra={"examples": [{"status": "queued"}]})

    status: Literal["queued", "duplicate"] = Field(
        description="`queued`: stored and handed to the worker; `duplicate`: stored already"
    )
