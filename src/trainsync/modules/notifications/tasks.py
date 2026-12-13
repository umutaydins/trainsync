"""`notify_new_activity`: one message per new activity, at most once (ADR 0012).

Enqueued by webhook processing after an `activity create` event was upserted (job id
`notify:{strava_activity_id}`). It goes to the linked chat of the activity's user (ADR 0036).
Backfill and incremental sync never enqueue it: they import history, which is not news.

An activity that a Hevy workout stands for is not announced (outcome `linked`, nothing claimed,
nothing sent; P9.15 spec item 7, A13): the workout's summary (`notify_hevy_workout`) is that
session's message. "Stands for" is what the match gives the activity now
(`hevy.match.workout_for_activity`): the stored link, or the link the match job queued with this
job has not written yet. When Strava arrives first there is no Hevy workout yet, so both messages
are sent.

Idempotency: claim the `(new_activity, id)` row in `notifications` (insert, `ON CONFLICT DO
NOTHING`), commit, then send. A definite failure releases the claim and arq retries the job with
backoff (at most `NOTIFY_MAX_TRIES` tries). An unknown outcome (timeout after the request went
out) keeps the claim: better one missed message than two. `claim_and_send` and `retry_or_give_up`
hold that rule once, for this job and for `notify_hevy_workout` (P9.15, `hevy_summary.py`).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
from arq import Retry
from arq.worker import func
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.clock import Clock, Sleep
from trainsync.core.logging import get_logger
from trainsync.core.metrics import NOTIFICATIONS
from trainsync.core.settings import Settings
from trainsync.integrations.notifier import (
    DeliveryUnknownError,
    Notifier,
    NotifyFailedError,
    NullNotifier,
)
from trainsync.integrations.telegram.client import TelegramApi
from trainsync.integrations.telegram.notifier import TelegramNotifier
from trainsync.modules.activities.models import Activity
from trainsync.modules.activities.reads import ReadRepository
from trainsync.modules.activities.router import ActivityOut
from trainsync.modules.chat.formatting import format_new_activity
from trainsync.modules.coach.context import using_context
from trainsync.modules.coach.packs import Messages
from trainsync.modules.coach.voice import CoachVoice
from trainsync.modules.hevy.match import workout_for_activity
from trainsync.modules.notifications.models import NotificationKind
from trainsync.modules.notifications.recipients import Recipient, recipient
from trainsync.modules.notifications.repository import NotificationRepository
from trainsync.modules.sync.context import job_log_context
from trainsync.modules.training.progression import Rules

log = get_logger(__name__)

NOTIFY_CTX_KEY = "trainsync_notify"
NOTIFY_MAX_TRIES = 5
RETRY_BASE = timedelta(seconds=10)


@dataclass(frozen=True, slots=True)
class NotifyDeps:
    sessionmaker: async_sessionmaker[AsyncSession]
    notifier: Notifier
    settings: Settings
    clock: Clock
    msg: Messages  # every tone and language; the user's are chosen per send (ADR 0036)
    # The progression rules `workout_detail` takes, as the coach's are (the Hevy summary, P9.15).
    rules: Rules
    # Max profanity in savage (ADR 0032): the notification gets an opener too. None: never.
    voice: CoachVoice | None = None


def build_notifier(
    settings: Settings, http: httpx.AsyncClient, sleep: Sleep
) -> tuple[Notifier, str | None]:
    """Telegram when a bot token is set, else the NullNotifier; and the owner's operations chat
    for stack alerts (`TELEGRAM_NOTIFY_CHAT_ID`, else the first bootstrap chat)."""
    chat_id = settings.notify_chat_id()
    if not settings.bot_enabled:
        return NullNotifier(), None
    api = TelegramApi(
        http,
        settings.telegram_bot_token,
        base_url=settings.telegram_api_base_url,
        sleep=sleep,
        max_attempts=2,  # one quick in-process retry; arq retries with backoff after that
    )
    return TelegramNotifier(api), str(chat_id) if chat_id is not None else None


def retry_delay(job_try: int) -> timedelta:
    """10 s, 30 s, 90 s, 270 s after try 1, 2, 3, 4."""
    return RETRY_BASE * int(3 ** (job_try - 1))


async def send_new_activity(deps: NotifyDeps, strava_activity_id: int) -> str:
    """Outcome: sent / duplicate / skipped (gone) / disabled / linked (a Hevy workout stands for
    it) / unknown. Raises `NotifyFailedError` after releasing the claim."""
    async with deps.sessionmaker() as session:
        user_id = await session.scalar(
            select(Activity.user_id).where(Activity.strava_activity_id == strava_activity_id)
        )
    if user_id is None:
        return count(deps, "skipped")  # unknown: deleted before we got here
    who = await recipient(deps.sessionmaker, deps.settings, user_id)
    if who is None:
        return count(deps, "disabled")  # the user linked no chat
    with using_context(who.context()):
        async with deps.sessionmaker() as session:
            reads = ReadRepository(session, who.user_id)
            row = await reads.activity(strava_activity_id, await reads.active_athlete_ids())
        if row is None:
            return count(deps, "skipped")  # deleted, or the athlete left, before we got here
        if await _hevy_workout_for(deps, who.user_id, strava_activity_id) is not None:
            log.info("notification_skipped", activity_id=strava_activity_id, reason="hevy_workout")
            return count(deps, "linked")
        activity = ActivityOut.from_row(row, include_raw=False)
        text = format_new_activity(activity, deps.settings.dashboard_public_url, deps.msg)
        if deps.voice is not None:
            text = await deps.voice.decorate(text)

    return await claim_and_send(
        deps,
        who,
        NotificationKind.NEW_ACTIVITY,
        strava_activity_id,
        text,
        fields={"activity_id": strava_activity_id},
    )


async def _hevy_workout_for(deps: NotifyDeps, user_id: int, strava_activity_id: int) -> int | None:
    """The user's Hevy workout that the match gives this activity now, within
    `HEVY_STRAVA_MATCH_MINUTES`; reads only."""
    window = timedelta(minutes=deps.settings.hevy_strava_match_minutes)
    async with deps.sessionmaker() as session:
        return await workout_for_activity(session, user_id, strava_activity_id, window)


async def claim_and_send(
    deps: NotifyDeps,
    who: Recipient,
    kind: NotificationKind,
    object_id: int,
    text: str,
    *,
    fields: Mapping[str, object],
    prefix: str = "",
) -> str:
    """Claim `(kind, object_id)` for the user, commit, then send (ADR 0012). Outcome: duplicate
    (claimed before) / sent / unknown (the claim stays). A definite failure releases the claim
    and raises, so a retry can claim it again. `fields` are the ids the lines carry, `prefix` the
    sender's prefix of the metric's outcome."""
    async with deps.sessionmaker.begin() as session:
        claimed = await NotificationRepository(session, who.user_id).claim(
            kind, object_id, deps.clock()
        )
    if not claimed:
        return count(deps, "duplicate", prefix)
    try:
        await deps.notifier.send(str(who.chat_id), text)
    except DeliveryUnknownError as exc:
        log.warning("notification_delivery_unknown", **fields, error=str(exc))
        return count(deps, "unknown", prefix)
    except Exception:
        # Definitely not delivered (or a bug): release, so a retry can claim it again.
        # Cancellation is not caught: the claim stays, like an unknown outcome.
        async with deps.sessionmaker.begin() as session:
            await NotificationRepository(session, who.user_id).release(kind, object_id)
        count(deps, "failed", prefix)
        raise
    log.info("notification_sent", **fields, channel=deps.notifier.channel)
    return count(deps, "sent", prefix)


def count(deps: NotifyDeps, outcome: str, prefix: str = "") -> str:
    """Count one outcome under the sender's prefix; answers the outcome without it."""
    NOTIFICATIONS.labels(deps.notifier.channel, f"{prefix}{outcome}").inc()
    return outcome


def retry_or_give_up(exc: NotifyFailedError, job_try: int, fields: Mapping[str, object]) -> str:
    """After a definite failure, the claim released: arq's `Retry` with backoff (at least
    Telegram's `retry_after`), or `gave_up` after the last try."""
    if job_try >= NOTIFY_MAX_TRIES:
        log.error("notification_gave_up", **fields, tries=job_try)
        return "gave_up"
    delay = retry_delay(job_try)
    if exc.retry_after is not None:
        delay = max(delay, timedelta(seconds=exc.retry_after))
    log.warning("notification_retry", error=str(exc), job_try=job_try, defer=delay)
    raise Retry(defer=delay) from None


async def notify_new_activity(ctx: dict[str, Any], strava_activity_id: int) -> str:
    with job_log_context(ctx, "notify_new_activity", activity_id=strava_activity_id):
        deps: NotifyDeps = ctx[NOTIFY_CTX_KEY]
        job_try: int = ctx.get("job_try") or 1
        try:
            return await send_new_activity(deps, strava_activity_id)
        except NotifyFailedError as exc:
            return retry_or_give_up(exc, job_try, {"activity_id": strava_activity_id})


notify_new_activity_job = func(
    notify_new_activity, name="notify_new_activity", max_tries=NOTIFY_MAX_TRIES
)
