"""Bot entry point: `python -m trainsync.entrypoints.bot`.

Without `TELEGRAM_BOT_TOKEN` the bot does not poll: it only serves its metrics and waits for a
shutdown signal, so the compose service stays up (and healthy) in a stack without a token.
SIGTERM / SIGINT stop it gracefully: the pending long poll is cancelled, a reply being sent is
finished, an explanation still under way is cancelled, the HTTP client is closed.
"""

import asyncio
import logging
import signal
from contextlib import AsyncExitStack

import anthropic
from prometheus_client import start_http_server
from redis.asyncio import Redis

from trainsync.core.clock import Clock, Sleep, real_sleep, utc_now
from trainsync.core.http import build_http_client
from trainsync.core.logging import configure_logging, get_logger, warn_dev_secrets
from trainsync.core.redis import create_redis
from trainsync.core.settings import Settings, get_settings
from trainsync.entrypoints.bot.dispatcher import Commands, Dispatcher, TextHandler
from trainsync.entrypoints.bot.polling import Poller
from trainsync.integrations.anthropic.planner import AnthropicPlanner
from trainsync.integrations.telegram.client import TelegramApi
from trainsync.modules.chat.assistant import TIMEOUT_S, Assistant, DailyQuota, RedisRateLimiter
from trainsync.modules.chat.checkin import CheckinFlow
from trainsync.modules.chat.coach import CoachFeature
from trainsync.modules.chat.common import Feature, RedisStateStore, StateStore
from trainsync.modules.chat.language import LanguageFeature
from trainsync.modules.chat.links import ChatLinks
from trainsync.modules.chat.nutrition import NutritionCommands
from trainsync.modules.chat.profanity import SwearFeature
from trainsync.modules.chat.proposals import ProposalFeature
from trainsync.modules.chat.read_api import ReadApi
from trainsync.modules.chat.training import TrainingCommands
from trainsync.modules.coach.mode import CoachMode, RedisSoftModeStore, SoftModeStore
from trainsync.modules.coach.packs import Messages, messages_for
from trainsync.modules.coach.voice import CoachVoice, build_voice

log = get_logger(__name__)


async def run(
    settings: Settings,
    stop: asyncio.Event,
    *,
    clock: Clock = utc_now,
    sleep: Sleep = real_sleep,
) -> None:
    configure_logging(settings)
    warn_dev_secrets(settings, log)
    # httpx logs request URLs at INFO, and Telegram URLs contain the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    async with AsyncExitStack() as stack:
        if settings.bot_metrics_port:
            server, _ = start_http_server(settings.bot_metrics_port)
            stack.callback(server.server_close)
            stack.callback(server.shutdown)
        if not settings.bot_enabled:
            log.info("bot_disabled", reason="TELEGRAM_BOT_TOKEN is empty")
            await stop.wait()
            return
        http = build_http_client(settings)
        stack.push_async_callback(http.aclose)
        telegram = TelegramApi(
            http, settings.telegram_bot_token, base_url=settings.telegram_api_base_url, sleep=sleep
        )
        read_api = ReadApi(http, settings.bot_api_base_url, settings.bot_read_api_key())
        msg = messages_for(settings)
        redis = create_redis(settings)
        stack.push_async_callback(redis.aclose)
        voice = build_voice(settings, redis, msg)
        soft = RedisSoftModeStore(redis)
        links = ChatLinks(read_api, clock, settings.bot_chat_cache_s)
        dispatcher = Dispatcher(
            telegram,
            Commands(read_api, clock, msg, voice),
            links,
            msg,
            await text_handler(settings, read_api, redis, stack, msg, clock=clock, mode=voice.mode),
            features=features(
                settings,
                read_api,
                RedisStateStore(redis),
                msg,
                clock=clock,
                voice=voice,
                soft=soft,
                links=links,
            ),
            voice=voice,
            dashboard_url=settings.dashboard_public_url,
        )
        stack.push_async_callback(dispatcher.close)
        log.info(
            "bot_startup",
            tone=settings.bot_tone,
            lang=settings.bot_lang,
            intensity=settings.bot_intensity,
            profanity=settings.bot_profanity,
            savage=voice.mode.configured,
            local_lines=voice.pack.local_count,
        )
        await Poller(telegram, dispatcher, sleep=sleep).run(stop)
    log.info("bot_shutdown")


def features(
    settings: Settings,
    api: ReadApi,
    store: StateStore,
    msg: Messages,
    *,
    clock: Clock,
    voice: CoachVoice | None = None,
    soft: SoftModeStore | None = None,
    links: ChatLinks | None = None,
) -> list[Feature]:
    """Check-in (P6.9; first, so a check-in answer is never taken for something else), the
    coach (P6.11, P6.13: distress and pain guards, savage triggers, /yumusak, /sert), /lang
    (P6.12), /swear (P6.13), training and nutrition commands (P6.8), the buttons of a proposal
    (P9.9). "Today" is the local day in the user's time zone (`CHECKIN_TZ` until they choose
    one)."""
    zone = settings.checkin_zone
    coach: list[Feature] = []
    if voice is not None and soft is not None:
        coach = [CoachFeature(api, voice, soft, clock, zone, msg, settings.workout_reminder_time)]
    if links is not None:
        coach.append(LanguageFeature(links, msg, voice))
        coach.append(SwearFeature(links, msg, voice))
    nutrition = NutritionCommands(
        api,
        store,
        clock,
        zone,
        msg,
        voice=voice,
        sugar_limit_g=settings.sugar_limit_g,
        high_sugar_per_100g=settings.high_sugar_per_100g,
    )
    return [
        CheckinFlow(api, store, clock, zone, msg, voice),
        *coach,
        TrainingCommands(api, store, clock, zone, msg),
        nutrition,
        ProposalFeature(api, store, msg),
    ]


async def text_handler(
    settings: Settings,
    read_api: ReadApi,
    redis: Redis,
    stack: AsyncExitStack,
    msg: Messages,
    *,
    clock: Clock,
    mode: CoachMode | None = None,
) -> TextHandler | None:
    """The natural-language assistant (P5.7), or None without `ANTHROPIC_API_KEY`."""
    if not settings.assistant_enabled:
        log.info("assistant_disabled", reason="ANTHROPIC_API_KEY is empty")
        return None
    client = anthropic.AsyncAnthropic(
        api_key=settings.anthropic_api_key.get_secret_value(), timeout=TIMEOUT_S, max_retries=1
    )
    stack.push_async_callback(client.close)
    assistant = Assistant(
        AnthropicPlanner(client, settings.assistant_model),
        read_api,
        RedisRateLimiter(redis, settings.assistant_rate_limit_per_hour, clock),
        clock,
        msg,
        mode=mode,
        profanity=settings.bot_profanity,
        daily=DailyQuota(redis, settings.assistant_daily_limit, clock),
    )
    log.info("assistant_enabled", model=settings.assistant_model)
    return assistant.answer


def main() -> None:
    settings = get_settings()

    async def _main() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        await run(settings, stop)

    asyncio.run(_main())
