"""P9.9, ADR 0048: a press of a proposal's button, from Telegram's update through the bot and the
real API to the database.

Alice and Bob have the same program, the same target and the same proposals (ADR 0035), so nothing
but their ids tells whose proposal a press decided.
"""

import asyncio
import json
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import API_KEY, signed_in
from tests.support.linked import link_chat
from tests.support.messages import NEUTRAL_EN
from tests.support.proposals import SUNDAY
from tests.support.proposed import User, add_user, propose, propose_targets
from tests.support.state import MemoryStateStore
from tests.support.telegram import (
    BOT_TOKEN,
    BOT_URL,
    TELEGRAM,
    SleepRecorder,
    message_update,
    ok,
)
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.entrypoints.bot.dispatcher import Commands, Dispatcher
from trainsync.entrypoints.bot.main import features
from trainsync.integrations.telegram.client import TelegramApi
from trainsync.integrations.telegram.client import Update as TelegramUpdate
from trainsync.modules.chat.links import ChatLinks
from trainsync.modules.chat.read_api import ReadApi
from trainsync.modules.chat.repository import TelegramChatRepository
from trainsync.modules.coach.packs import Messages, NeutralKey, messages_for
from trainsync.modules.nutrition.models import NutritionProfile
from trainsync.modules.proposals.models import Proposal, ProposalKind
from trainsync.modules.proposals.repository import ProposalRepository
from trainsync.modules.training.models import ChangeSource, ProgramVersion
from trainsync.modules.training.repository import ProgramRepository

type Sessions = async_sessionmaker[AsyncSession]

UTC_ZONE = ZoneInfo("UTC")
NOW = datetime(2026, 12, 13, 20, 45, tzinfo=UTC)
APPROVE, REJECT = "a", "r"
TEXT = NEUTRAL_EN.neutral
APPROVED = "Approved. The changes are in your program."
REJECTED = "Rejected. Your program stays as it is."
NEW_TARGET = "Approved. New in your daily targets: 130 g of protein."
SAME_TARGETS = "Rejected. Your targets stay as they are."
WAS_APPROVED = TEXT(NeutralKey.PROPOSAL_WAS_APPROVED)
WAS_REJECTED = TEXT(NeutralKey.PROPOSAL_WAS_REJECTED)
GONE = TEXT(NeutralKey.PROPOSAL_GONE)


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
            self.settings, api, MemoryStateStore(), msg, clock=lambda: self.now, links=links
        )
        commands = Commands(api, lambda: self.now, msg)
        return Dispatcher(telegram, commands, links, msg, features=groups)

    def _bodies(self, method: str) -> list[dict[str, Any]]:
        calls = self.telegram[method].calls
        return [json.loads(call.request.content) for call in calls]

    @property
    def messages(self) -> list[str]:
        return [body["text"] for body in self._bodies("sendMessage")]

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


@pytest.fixture
async def world(sessionmaker: Sessions, integration_settings: Settings) -> AsyncIterator[World]:
    alice = await add_user(sessionmaker, "alice@example.com", UTC_ZONE, 1001, 115)
    bob = await add_user(sessionmaker, "bob@example.com", UTC_ZONE, 1002, 115, lang="tr")
    app = create_app(integration_settings)
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(LifespanManager(app))
        api_http = await stack.enter_async_context(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app))
        )
        telegram_http = await stack.enter_async_context(httpx.AsyncClient())
        telegram = stack.enter_context(respx.mock(assert_all_called=False))
        for method in ("sendMessage", "answerCallbackQuery", "editMessageReplyMarkup"):
            telegram.post(f"{BOT_URL}/{method}", name=method).mock(return_value=ok({}))
        made = World(
            sessionmaker, app, api_http, telegram_http, telegram, integration_settings, alice, bob
        )
        app.state.clock = lambda: made.now
        for user in (alice, bob):
            made.ids[user.id] = (
                await propose(sessionmaker, user),
                await propose_targets(sessionmaker, user),
            )
        yield made


# The kind, the button, what it says, what it says the second time, and what Alice has then.
DECISIONS = [
    pytest.param(
        0,
        APPROVE,
        APPROVED,
        WAS_APPROVED,
        BEFORE._replace(version=2, versions=2, sets=6, proposals=["approved", "pending"]),
        id="a program, approved",
    ),
    pytest.param(
        0,
        REJECT,
        REJECTED,
        WAS_REJECTED,
        BEFORE._replace(proposals=["rejected", "pending"]),
        id="a program, rejected",
    ),
    pytest.param(
        1,
        APPROVE,
        NEW_TARGET,
        WAS_APPROVED,
        BEFORE._replace(protein=130, proposals=["pending", "approved"]),
        id="targets, approved",
    ),
    pytest.param(
        1,
        REJECT,
        SAME_TARGETS,
        WAS_REJECTED,
        BEFORE._replace(proposals=["pending", "rejected"]),
        id="targets, rejected",
    ),
]


# ---------------------------------------------------------------- exactly once


@pytest.mark.parametrize(("kind", "action", "said", "again", "after"), DECISIONS)
async def test_the_same_update_twice_decides_once(
    world: World, kind: int, action: str, said: str, again: str, after: Stands
) -> None:
    """As Telegram delivers it again to a bot that stopped before it confirmed the first."""
    update = press(world.alice.chat, world.ids[world.alice.id][kind], action)
    await world.bot().handle(update)
    assert await world.stands(world.alice) == after
    await world.bot().handle(update)
    assert await world.stands(world.alice) == after
    assert await world.stands(world.bob) == BEFORE
    assert (world.messages, world.toasts) == ([said], ["", again])
    assert world.buttons_off == 2


@pytest.mark.parametrize(("kind", "action", "said", "again", "after"), DECISIONS)
async def test_the_other_button_afterwards_changes_nothing_and_says_what_is_true(
    world: World, kind: int, action: str, said: str, again: str, after: Stands
) -> None:
    bot, proposal_id = world.bot(), world.ids[world.alice.id][kind]
    other = REJECT if action == APPROVE else APPROVE
    await bot.handle(press(world.alice.chat, proposal_id, action, 500))
    await bot.handle(press(world.alice.chat, proposal_id, other, 501))
    assert await world.stands(world.alice) == after
    assert (world.messages, world.toasts) == ([said, again], ["", ""])


async def test_two_presses_at_once_make_one_version(world: World) -> None:
    """Both find the proposal waiting before either decides it."""
    program, _ = world.ids[world.alice.id]
    both, real, found = asyncio.Barrier(2), ProposalRepository.get, Counter[str]()

    async def together(self: ProposalRepository, proposal_id: int) -> Proposal | None:
        row = await real(self, proposal_id)
        if row is not None and found.total() < 2:
            found[row.status] += 1
            await both.wait()
        return row

    presses = [press(world.alice.chat, program, APPROVE, number) for number in (500, 501)]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ProposalRepository, "get", together)
        async with asyncio.timeout(20):  # red instead of waiting for a second one that never comes
            await asyncio.gather(*(world.bot().handle(one) for one in presses))
    assert found == {"pending": 2}
    stands = await world.stands(world.alice)
    assert stands == BEFORE._replace(
        version=2, versions=2, sets=6, proposals=["approved", "pending"]
    )
    assert (world.messages, sorted(world.toasts)) == ([APPROVED], ["", WAS_APPROVED])


async def test_yes_and_no_at_once_make_one_decision_and_both_hear_it(world: World) -> None:
    program, _ = world.ids[world.alice.id]
    await asyncio.gather(
        world.bot().handle(press(world.alice.chat, program, APPROVE, 500)),
        world.bot().handle(press(world.alice.chat, program, REJECT, 501)),
    )
    stands = await world.stands(world.alice)
    if stands.proposals[0] == "approved":
        assert (stands.version, stands.sets) == (2, 6)
        assert sorted(world.messages) == sorted([APPROVED, WAS_APPROVED])
    else:
        assert stands == BEFORE._replace(proposals=["rejected", "pending"])
        assert sorted(world.messages) == sorted([REJECTED, WAS_REJECTED])


@pytest.mark.parametrize(
    ("on_the_web", "action", "message", "toast"),
    [
        pytest.param("approve", APPROVE, None, WAS_APPROVED, id="yes there, yes here"),
        pytest.param("approve", REJECT, WAS_APPROVED, "", id="yes there, no here"),
        pytest.param("reject", REJECT, None, WAS_REJECTED, id="no there, no here"),
        pytest.param("reject", APPROVE, WAS_REJECTED, "", id="no there, yes here"),
    ],
)
async def test_a_press_after_a_decision_on_the_web_changes_nothing(
    world: World, on_the_web: str, action: str, message: str | None, toast: str
) -> None:
    program, _ = world.ids[world.alice.id]
    async with signed_in(world.app, world.alice.account) as web:
        response = await web.post(f"/v1/proposals/{program}/{on_the_web}", json={})
    assert response.status_code == 200, response.text
    decided = await world.stands(world.alice)
    assert decided.proposals[0] == ("approved" if on_the_web == "approve" else "rejected")
    await world.bot().handle(press(world.alice.chat, program, action))
    assert await world.stands(world.alice) == decided
    assert world.messages == ([] if message is None else [message])
    assert (world.toasts, world.buttons_off) == ([toast], 1)


# ---------------------------------------------------------------- whose press it is


@pytest.mark.parametrize("kind", [0, 1], ids=["a program", "targets"])
@pytest.mark.parametrize("action", [APPROVE, REJECT])
async def test_a_button_acts_for_whoever_the_chat_belongs_to_by_now(
    world: World, action: str, kind: int
) -> None:
    """Alice's chat is Bob's since a moment ago, and the bot still remembers her: the button under
    her proposal decides nothing for either, and one under his decides his, in his language."""
    bot, chat = world.bot(), world.alice.chat
    await bot.handle(TelegramUpdate.model_validate(message_update(499, chat, "/help")))
    await link_chat(world.sessionmaker, chat, world.bob.id)
    world.now += timedelta(seconds=5)
    of_alice, of_bob = world.ids[world.alice.id][kind], world.ids[world.bob.id][kind]
    await bot.handle(press(chat, of_alice, action, 500))
    assert await world.stands(world.alice) == await world.stands(world.bob) == BEFORE
    await bot.handle(press(chat, of_bob, action, 501))
    assert await world.stands(world.alice) == BEFORE
    decided = ["pending", "pending"]
    decided[kind] = "approved" if action == APPROVE else "rejected"
    assert (await world.stands(world.bob)).proposals == decided
    _, gone, done = world.messages
    assert gone == "Bu öneri artık yok ya da bu sohbete bağlı hesaba ait değil."  # noqa: RUF001
    assert done.startswith("Onaylandı." if action == APPROVE else "Reddedildi.")  # noqa: RUF001


async def test_a_chat_unlinked_a_moment_ago_decides_nothing(world: World) -> None:
    bot, chat = world.bot(), world.alice.chat
    await bot.handle(TelegramUpdate.model_validate(message_update(499, chat, "/help")))
    async with world.sessionmaker.begin() as session:
        assert await TelegramChatRepository(session).unlink_user(world.alice.id)
    world.now += timedelta(seconds=5)
    await bot.handle(press(chat, world.ids[world.alice.id][0], APPROVE))
    assert await world.stands(world.alice) == BEFORE
    assert world.toasts == [TEXT(NeutralKey.LINK_HINT, url="")]
    assert (len(world.messages), world.buttons_off) == (1, 0)  # the help alone


@pytest.mark.parametrize("kind", [0, 1], ids=["a program", "targets"])
async def test_another_user_s_proposal_answers_as_one_that_is_gone(world: World, kind: int) -> None:
    """Their targets are the same too, so one of Bob's would fit Alice's profile."""
    of_bob = world.ids[world.bob.id][kind]
    for number, action in enumerate((APPROVE, REJECT), start=500):
        await world.bot().handle(press(world.alice.chat, of_bob, action, number))
    assert await world.stands(world.alice) == await world.stands(world.bob) == BEFORE
    assert world.messages == [GONE, GONE]


# ---------------------------------------------------------------- what no longer stands


async def _the_program_changed(world: World) -> None:
    content = world.alice.content.model_copy(update={"weeks": 12})
    async with world.sessionmaker.begin() as session:
        await ProgramRepository(session, world.alice.id).change(
            world.alice.program, content, source=ChangeSource.USER
        )


async def _the_target_changed(world: World) -> None:
    async with world.sessionmaker.begin() as session:
        await session.execute(
            update(NutritionProfile)
            .where(NutritionProfile.user_id == world.alice.id)
            .values(protein_target_g=121)
        )


async def _eight_days_passed(world: World) -> None:
    world.now = datetime.combine(SUNDAY + timedelta(days=8), NOW.timetz())


async def _a_later_review_ran(world: World) -> None:
    async with world.sessionmaker.begin() as session:
        for kind in ProposalKind:
            await ProposalRepository(session, world.alice.id).expire(
                kind, SUNDAY + timedelta(days=7), NOW
            )


async def _the_program_is_gone(world: World) -> None:
    async with signed_in(world.app, world.alice.account) as web:
        response = await web.delete(f"/v1/training/programs/{world.alice.program}")
    assert response.status_code == 204, response.text


STALE, EXPIRED = TEXT(NeutralKey.PROPOSAL_STALE), TEXT(NeutralKey.PROPOSAL_EXPIRED)


@pytest.mark.parametrize(
    ("happened", "kind", "to_yes", "to_no"),
    [
        pytest.param(_the_program_changed, 0, STALE, REJECTED, id="the program changed"),
        pytest.param(_the_target_changed, 1, STALE, SAME_TARGETS, id="the target changed"),
        pytest.param(_eight_days_passed, 1, STALE, SAME_TARGETS, id="eight days passed"),
        pytest.param(_a_later_review_ran, 0, EXPIRED, EXPIRED, id="a program's, expired"),
        pytest.param(_a_later_review_ran, 1, EXPIRED, EXPIRED, id="targets, expired"),
        pytest.param(_the_program_is_gone, 0, GONE, GONE, id="the program is gone"),
    ],
)
@pytest.mark.parametrize("action", [APPROVE, REJECT])
async def test_a_late_press_hears_what_became_of_it(
    world: World, happened: Any, kind: int, to_yes: str, to_no: str, action: str
) -> None:
    """A stale one can still be rejected. No late press writes a version or a target."""
    await happened(world)
    written = select(func.count()).select_from(ProgramVersion)
    target = select(NutritionProfile.protein_target_g).where(
        NutritionProfile.user_id == world.alice.id
    )
    async with world.sessionmaker() as session:
        before = (await session.scalar(written), await session.scalar(target))
    await world.bot().handle(press(world.alice.chat, world.ids[world.alice.id][kind], action))
    async with world.sessionmaker() as session:
        assert (await session.scalar(written), await session.scalar(target)) == before
    assert world.messages == [to_yes if action == APPROVE else to_no]
    assert (world.toasts, world.buttons_off) == ([""], 1)
