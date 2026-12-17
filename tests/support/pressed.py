"""A press of a proposal's button, from Telegram's update through the bot and the real API to the
database (P9.9).

Alice and Bob have the same program, the same target and the same proposals (ADR 0035), so nothing
but their ids tells whose proposal a press decided or explained.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

import httpx
import respx
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import API_KEY
from tests.support.proposed import User, add_user, propose, propose_targets
from tests.support.telegram import BOT_TOKEN, BOT_URL, TELEGRAM, SleepRecorder, ok
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.entrypoints.bot.dispatcher import Commands, Dispatcher
from trainsync.entrypoints.bot.main import features
from trainsync.integrations.telegram.client import TelegramApi
from trainsync.integrations.telegram.client import Update as TelegramUpdate
from trainsync.modules.chat.common import RedisStateStore
from trainsync.modules.chat.links import ChatLinks
from trainsync.modules.chat.read_api import ReadApi
from trainsync.modules.coach.packs import Messages, messages_for
from trainsync.modules.nutrition.models import NutritionProfile
from trainsync.modules.proposals.models import Proposal
from trainsync.modules.training.models import ProgramVersion
from trainsync.modules.training.repository import ProgramRepository

type Sessions = async_sessionmaker[AsyncSession]

UTC_ZONE = ZoneInfo("UTC")
NOW = datetime(2026, 12, 13, 20, 45, tzinfo=UTC)


class Stands(NamedTuple):
    """What a user has by now."""

    version: int
    versions: int
    sets: int
    protein: int | None
    proposals: list[str]


# One program of five sets in its first version, 115 g of protein, and both proposals waiting.
BEFORE = Stands(1, 1, 5, 115, ["pending", "pending"])


@dataclass
class World:
    sessionmaker: Sessions
    app: FastAPI
    api_http: httpx.AsyncClient
    telegram_http: httpx.AsyncClient
    telegram: respx.MockRouter
    settings: Settings
    alice: User
    bob: User
    ids: dict[int, tuple[int, int]] = field(default_factory=dict)  # program, targets
    now: datetime = NOW

    def bot(self) -> Dispatcher:
        """A bot process with nothing in its memory, wired as `main.run` wires it, without the
        savage coach."""
        api = ReadApi(self.api_http, "http://api", SecretStr(API_KEY))
        telegram = TelegramApi(
            self.telegram_http, SecretStr(BOT_TOKEN), base_url=TELEGRAM, sleep=SleepRecorder()
        )
        msg: Messages = messages_for(self.settings)
        links = ChatLinks(api, lambda: self.now, self.settings.bot_chat_cache_s)
        groups = features(
            self.settings,
            api,
            RedisStateStore(self.app.state.redis),
            msg,
            clock=lambda: self.now,
            links=links,
        )
        commands = Commands(api, lambda: self.now, msg)
        return Dispatcher(telegram, commands, links, msg, features=groups)

    def _bodies(self, method: str) -> list[dict[str, Any]]:
        calls = self.telegram[method].calls
        return [json.loads(call.request.content) for call in calls]

    @property
    def sent(self) -> list[dict[str, Any]]:
        return self._bodies("sendMessage")

    @property
    def messages(self) -> list[str]:
        return [body["text"] for body in self.sent]

    @property
    def toasts(self) -> list[str]:
        return [body.get("text", "") for body in self._bodies("answerCallbackQuery")]

    @property
    def buttons_off(self) -> int:
        return self.telegram["editMessageReplyMarkup"].call_count

    async def stands(self, user: User) -> Stands:
        async with self.sessionmaker() as session:
            tree = await ProgramRepository(session, user.id).tree(user.program)
            assert tree is not None
            versions = await session.scalar(
                select(func.count())
                .select_from(ProgramVersion)
                .where(ProgramVersion.program_id == user.program)
            )
            protein = await session.scalar(
                select(NutritionProfile.protein_target_g).where(NutritionProfile.user_id == user.id)
            )
            statuses = await session.scalars(
                select(Proposal.status).where(Proposal.user_id == user.id).order_by(Proposal.id)
            )
            ((_, (planned, *_)), *_) = tree.days
            return Stands(
                tree.program.current_version, versions or 0, planned.sets, protein, list(statuses)
            )


def press(chat: int, proposal_id: int, action: str, update_id: int = 500) -> TelegramUpdate:
    query = {
        "id": f"cq-{update_id}",
        "data": f"pr:{proposal_id}:{action}",
        "message": {"message_id": 70, "chat": {"id": chat}},
    }
    return TelegramUpdate.model_validate({"update_id": update_id, "callback_query": query})


async def finished(bot: Dispatcher) -> None:
    """Until nothing runs beside the bot's loop any more; red instead of a wait without an end."""
    async with asyncio.timeout(20):
        while bot._beside:
            await asyncio.wait(set(bot._beside))


@asynccontextmanager
async def pressing(sessionmaker: Sessions, settings: Settings) -> AsyncIterator[World]:
    """Two users whose proposals wait, and the API they are answered by."""
    alice = await add_user(sessionmaker, "alice@example.com", UTC_ZONE, 1001, 115)
    bob = await add_user(sessionmaker, "bob@example.com", UTC_ZONE, 1002, 115, lang="tr")
    app = create_app(settings)
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(LifespanManager(app))
        api_http = await stack.enter_async_context(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app))
        )
        telegram_http = await stack.enter_async_context(httpx.AsyncClient())
        telegram = stack.enter_context(respx.mock(assert_all_called=False))
        for method in ("sendMessage", "answerCallbackQuery", "editMessageReplyMarkup"):
            telegram.post(f"{BOT_URL}/{method}", name=method).mock(return_value=ok({}))
        made = World(sessionmaker, app, api_http, telegram_http, telegram, settings, alice, bob)
        app.state.clock = lambda: made.now
        for user in (alice, bob):
            made.ids[user.id] = (
                await propose(sessionmaker, user),
                await propose_targets(sessionmaker, user),
            )
        yield made
