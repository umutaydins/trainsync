"""arq worker entry point: `arq trainsync.entrypoints.worker.settings.WorkerSettings`.

Shared resources (DB engine, Redis, the one httpx client, TokenManager, StravaClient) are created
in `startup` and closed in `shutdown`; jobs reach them through the typed `WorkerContext`. The Hevy
jobs reach theirs through `HevyDeps` (ADR 0040), and so does the Hevy webhook handler, which
`process_webhook_event` finds in `WorkerContext.webhook_handlers` (P9.15); the two weekly reviews
reach theirs through `ProposalDeps` (ADR 0045, ADR 0046); the read of an Apple Health export and
its sweep through `HealthImportDeps` (ADR 0050).
"""

import os
from contextlib import AsyncExitStack
from datetime import timedelta
from functools import partial
from typing import Any, ClassVar

from arq.connections import ArqRedis, RedisSettings
from prometheus_client import start_http_server

from trainsync.core.clock import Clock, Sleep, real_sleep, utc_now
from trainsync.core.crypto import TokenCipher
from trainsync.core.db import create_engine, create_sessionmaker
from trainsync.core.http import build_http_client
from trainsync.core.jobs import ArqJobQueue
from trainsync.core.logging import configure_logging, get_logger, warn_dev_secrets
from trainsync.core.settings import BotLang, Settings, get_settings
from trainsync.integrations.hevy.client import build_hevy_client
from trainsync.integrations.strava.breaker_status import RedisBreakerPublisher, process_name
from trainsync.integrations.strava.budget import RateBudget
from trainsync.integrations.strava.client import StravaClient
from trainsync.modules.apple_health.import_job import HealthImportDeps
from trainsync.modules.apple_health.tasks import (
    HEALTH_IMPORT_CTX_KEY,
    health_import_read_job,
    health_import_sweep_cron,
)
from trainsync.modules.coach.packs import NEUTRAL_TEXTS, NeutralKey, messages_for
from trainsync.modules.coach.voice import build_voice
from trainsync.modules.hevy.access import HevyAccess
from trainsync.modules.hevy.tasks import (
    HEVY_CTX_KEY,
    HevyDeps,
    hevy_backfill_job,
    hevy_body_cron,
    hevy_disconnect_job,
    hevy_match_activities_job,
    hevy_push_routines_job,
    hevy_reproject_job,
    hevy_routines_cron,
    hevy_sync_body_job,
    hevy_sync_cron,
    hevy_sync_job,
    hevy_sync_templates_job,
    hevy_templates_cron,
)
from trainsync.modules.hevy.webhook import handle_webhook_event
from trainsync.modules.notifications.alerts import ALERTS_CTX_KEY, alerts_cron, build_alert_deps
from trainsync.modules.notifications.checkin import (
    CHECKIN_CTX_KEY,
    build_checkin_deps,
    checkin_cron,
)
from trainsync.modules.notifications.coach import (
    COACH_CTX_KEY,
    COACH_JOBS,
    build_coach_deps,
    coach_cron,
)
from trainsync.modules.notifications.digest import (
    DIGEST_CTX_KEY,
    build_digest_deps,
    digest_cron,
)
from trainsync.modules.notifications.hevy_summary import notify_hevy_workout_job
from trainsync.modules.notifications.proposals import proposals_cron
from trainsync.modules.notifications.tasks import (
    NOTIFY_CTX_KEY,
    NotifyDeps,
    build_notifier,
    notify_new_activity_job,
)
from trainsync.modules.proposals.tasks import (
    PROPOSALS_CTX_KEY,
    ProposalDeps,
    program_reviews_cron,
    review_nutrition_job,
    review_program_job,
)
from trainsync.modules.strava.token_repository import SqlTokenStore
from trainsync.modules.strava.tokens import RedisRefreshLock, TokenManager
from trainsync.modules.sync.backfill import backfill_job
from trainsync.modules.sync.context import CTX_KEY, WorkerContext
from trainsync.modules.sync.disconnect import strava_disconnect_job
from trainsync.modules.sync.incremental import incremental_cron, incremental_job
from trainsync.modules.sync.models import WebhookSource
from trainsync.modules.sync.webhook_retry import retry_webhooks_cron
from trainsync.modules.sync.webhooks import process_webhook_event_job
from trainsync.modules.training.workout_detail import progression_rules
from trainsync.modules.users.lifecycle import purge_user_job

log = get_logger(__name__)

_DEFAULT_REDIS_URL: str = Settings.model_fields["redis_url"].default


async def startup(ctx: dict[str, Any]) -> None:
    """`ctx` may carry pre-built `settings` / `clock` / `sleep` (tests); otherwise defaults."""
    settings: Settings = ctx.get("settings") or get_settings()
    configure_logging(settings)
    clock: Clock = ctx.get("clock") or utc_now
    sleep: Sleep = ctx.get("sleep") or real_sleep
    redis: ArqRedis = ctx["redis"]

    stack = AsyncExitStack()
    engine = create_engine(settings)
    stack.push_async_callback(engine.dispose)
    sessionmaker = create_sessionmaker(engine)
    http = build_http_client(settings)
    stack.push_async_callback(http.aclose)

    if settings.worker_metrics_port:
        # One registry per process (ADR 0010); Prometheus scrapes each worker on this port.
        server, _ = start_http_server(settings.worker_metrics_port)
        stack.callback(server.server_close)  # LIFO: runs after shutdown()
        stack.callback(server.shutdown)
    budget = RateBudget(redis, clock)
    strava = StravaClient(
        http,
        settings,
        clock=clock,
        sleep=sleep,
        budget=budget,
        breaker_listener=RedisBreakerPublisher(redis, process_name("worker"), clock),
    )
    tokens = TokenManager(
        SqlTokenStore(sessionmaker, TokenCipher.from_settings(settings)),
        RedisRefreshLock(redis),
        strava,
        clock=clock,
        sleep=sleep,
    )
    strava.with_token_provider(tokens)
    # Built whether Hevy is on or off; `HevyAccess` refuses every call while it is off.
    hevy = build_hevy_client(
        http, settings, redis, process_name("worker"), clock=clock, sleep=sleep
    )
    access = HevyAccess(
        sessionmaker, TokenCipher.from_settings(settings), hevy, enabled=settings.hevy_enabled
    )
    hevy_deps = HevyDeps(
        sessionmaker,
        access,
        clock,
        ArqJobQueue(redis),
        enabled=settings.hevy_enabled,
        backfill_pages=settings.hevy_backfill_pages_per_job,
        sync_interval_minutes=settings.hevy_sync_interval_minutes,
        events_overlap=timedelta(minutes=settings.hevy_events_overlap_minutes),
        summary_max_age=timedelta(minutes=settings.hevy_summary_max_age_minutes),
        strava_match=timedelta(minutes=settings.hevy_strava_match_minutes),
        body_pages=settings.hevy_body_pages,
        progression=progression_rules(settings),
        routine_note=partial(routine_note, settings.bot_lang),
    )
    ctx[HEVY_CTX_KEY] = hevy_deps
    ctx[PROPOSALS_CTX_KEY] = ProposalDeps(sessionmaker, settings, clock, ArqJobQueue(redis))
    ctx[HEALTH_IMPORT_CTX_KEY] = HealthImportDeps(
        sessionmaker, settings, clock, ArqJobQueue(redis), sleep
    )
    ctx[CTX_KEY] = WorkerContext(
        settings=settings,
        engine=engine,
        sessionmaker=sessionmaker,
        redis=redis,
        strava=strava,
        tokens=tokens,
        budget=budget,
        clock=clock,
        sleep=sleep,
        exit_stack=stack,
        webhook_handlers={WebhookSource.HEVY: partial(handle_webhook_event, hevy_deps)},
    )
    notifier, chat_ref = build_notifier(settings, http, sleep)
    msg = messages_for(settings)
    voice = build_voice(settings, redis, msg)
    ctx[NOTIFY_CTX_KEY] = NotifyDeps(
        sessionmaker, notifier, settings, clock, msg, progression_rules(settings), voice
    )
    ctx[ALERTS_CTX_KEY] = build_alert_deps(settings, sessionmaker, redis, notifier, chat_ref, clock)
    ctx[CHECKIN_CTX_KEY] = build_checkin_deps(
        settings, sessionmaker, http, clock, sleep, msg, voice
    )
    ctx[DIGEST_CTX_KEY] = build_digest_deps(
        settings, sessionmaker, http, redis, clock, sleep, msg, voice
    )
    ctx[COACH_CTX_KEY] = build_coach_deps(
        settings, sessionmaker, http, redis, clock, sleep, messages_for(settings)
    )
    log.info(
        "worker_startup",
        env=settings.env,
        notifier=notifier.channel,
        checkin=settings.bot_enabled and settings.checkin_enabled is not False,
        coach=settings.bot_enabled and settings.coach_messages_enabled is not False,
        digests=settings.bot_enabled and settings.stats_digest_enabled is not False,
        intensity=settings.bot_intensity,
        profanity=settings.bot_profanity,
        alerts=chat_ref is not None,
        backup_dir=settings.backup_dir or None,
    )
    warn_dev_secrets(settings, log)


def routine_note(default: BotLang, lang: str | None) -> str:
    """The note of a routine the push sends, in the user's language, else `BOT_LANG` (A4 of
    docs/log/P9.17-brief.md): `hevy` cannot read the message packs."""
    chosen: BotLang = "tr" if (lang or default) == "tr" else "en"
    return NEUTRAL_TEXTS[chosen][NeutralKey.HEVY_ROUTINE_NOTE]


async def shutdown(ctx: dict[str, Any]) -> None:
    context: WorkerContext | None = ctx.get(CTX_KEY)
    if context is not None:
        await context.exit_stack.aclose()
    log.info("worker_shutdown")


async def ping(ctx: dict[str, Any]) -> str:
    return "pong"


class WorkerSettings:
    functions: ClassVar[list[Any]] = [
        ping,
        backfill_job,
        incremental_job,
        process_webhook_event_job,
        notify_new_activity_job,
        notify_hevy_workout_job,
        strava_disconnect_job,
        purge_user_job,
        hevy_disconnect_job,
        hevy_sync_templates_job,
        hevy_reproject_job,
        hevy_backfill_job,
        hevy_sync_job,
        hevy_match_activities_job,
        hevy_sync_body_job,
        hevy_push_routines_job,
        review_program_job,
        review_nutrition_job,
        health_import_read_job,
        *COACH_JOBS,
    ]
    cron_jobs: ClassVar[list[Any]] = [
        incremental_cron,
        retry_webhooks_cron,
        checkin_cron,
        alerts_cron,
        coach_cron,
        digest_cron,
        proposals_cron,
        hevy_templates_cron,
        hevy_sync_cron,
        hevy_body_cron,
        hevy_routines_cron,
        program_reviews_cron,
        health_import_sweep_cron,
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(os.environ.get("REDIS_URL", _DEFAULT_REDIS_URL))
    max_jobs = 10
    job_timeout = 1800  # a full backfill of a long history can take a while
    max_tries = 5
    keep_result = 3600
