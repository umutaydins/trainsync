"""Processing a stored Hevy webhook event (P9.15 spec item 4; ADR 0040, "Webhook").

`process_webhook_event` in `modules/sync` claims the event and keeps its status, its metric and
its retries (ADR 0008); it hands the event to `handle_webhook_event`, which the worker's
composition root injects (a `SourceHandler`), so neither module imports the other. The event
names a user and a Hevy workout id and nothing else; the workout is fetched with that user's key
and applied as the incremental sync applies it (P9.14), so a delivery for an id that is not the
user's gets Hevy's 404 and writes nothing (R4).

Outcomes (A9): `applied` (rows written), `unchanged` (the sync brought it first), `not_found`
(Hevy has no such workout for this user: nothing is written; a deletion comes with the sync),
`ignored` (Hevy off, no connection, a connection that is `invalid` or being removed: the sync
imports the workout once a key works), `deferred` (a rate limit or the open breaker: the event
goes back to `pending` until then). An outage or any other error is raised: the event is
`failed`, and the retry cron tries it again as it does a Strava event.

A workout this apply inserted gets its summary queued (P9.15 spec item 6, R5); an edit, or a
workout the sync brought first, gets none. An apply that wrote queues the routine push while the
user's push is on (P9.17, Q9).
"""

from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime

from pydantic import SecretStr

from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.errors import HevyCircuitOpen, HevyNotFound, HevyRateLimited
from trainsync.integrations.hevy.models import Workout
from trainsync.modules.hevy.access import HevyPausedError
from trainsync.modules.hevy.apply import TEMPLATE_SYNC_DEFER, AppliedEvent, apply_updated
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.hevy.routine_push import queue_push
from trainsync.modules.hevy.summary import WEBHOOK, queue_summary
from trainsync.modules.hevy.tasks import HevyDeps

# The outcomes, the `status` of `webhook_events_total{aspect="hevy:workout"}` once processed.
APPLIED = "applied"
UNCHANGED = "unchanged"
NOT_FOUND = "not_found"
IGNORED = "ignored"
DEFERRED = "deferred"  # the word `modules/sync` puts the event back to `pending` on


class HevyEventPayloadError(Exception):
    """A stored Hevy event without a user id or a workout id: the intake writes both, so this is
    a row nobody should have written. The event fails and ends as a dead letter."""


def fetch_workout(workout_id: str) -> Callable[[HevyClient, SecretStr], Awaitable[Workout]]:
    """The workout, at high priority: a user is waiting for it (ADR 0040, "Budget")."""

    async def request(hevy: HevyClient, key: SecretStr) -> Workout:
        return await hevy.workout(key, workout_id, priority="high")

    return request


async def handle_webhook_event(
    deps: HevyDeps, payload: Mapping[str, object], received_at: datetime
) -> tuple[str, datetime | None]:
    """Process one Hevy event: `last_webhook_at`, the fetch with no session open, the apply.
    Answers the outcome, and for `deferred` when to try again."""
    user_id, workout_id = _ids(payload)
    async with deps.sessionmaker.begin() as session:
        # A transaction of its own, which writes nothing versioned (ADR 0038): it waits for a
        # writer of the user's Hevy rows but holds nothing one waits for.
        live = await HevyConnectionRepository(session, user_id).store_webhook_received(received_at)
    if not live:
        return IGNORED, None
    try:
        workout = await deps.access.call(user_id, fetch_workout(workout_id))
    except HevyPausedError:
        return IGNORED, None
    except HevyNotFound:
        return NOT_FOUND, None
    except (HevyRateLimited, HevyCircuitOpen) as exc:
        return DEFERRED, exc.retry_at
    # The connection first, held exclusively, then the workout (ADR 0040, "One user's Hevy
    # writers take turns").
    applied = await apply_updated(
        deps.sessionmaker, user_id, workout, deps.clock(), match_window=deps.strava_match
    )
    if applied.event is None:
        return IGNORED, None  # the connection is being removed: nothing was written
    if applied.inserted is not None:
        await queue_summary(deps.queue, user_id, applied.inserted, WEBHOOK)
    if applied.unlinked:
        await deps.queue.enqueue_hevy_sync_templates(user_id, defer=TEMPLATE_SYNC_DEFER)
    if applied.event is not AppliedEvent.UPDATED:
        return UNCHANGED, None
    await queue_push(deps.queue, deps.sessionmaker, user_id, WEBHOOK)
    return APPLIED, None


def _ids(payload: Mapping[str, object]) -> tuple[int, str]:
    user_id, workout_id = payload.get("user_id"), payload.get("workout_id")
    if not isinstance(user_id, int) or not isinstance(workout_id, str):
        raise HevyEventPayloadError("hevy webhook event without user_id or workout_id")
    return user_id, workout_id
