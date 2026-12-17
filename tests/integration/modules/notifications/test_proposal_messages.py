"""P9.9, ADR 0048: the worker sends each proposal of the weekly reviews once, to its own user's
chat, from the review on until the end of the day after it.

Two users throughout (ADR 0035), each with a proposal for their program and one for their targets,
of Sunday the 13th of December 2026. Their days are not UTC's:

- Alice, in Auckland (UTC+13): her Sunday 20:40 is Sunday 07:40 UTC, and her Tuesday begins on
  Monday at 11:00 UTC.
- Bob, in Los Angeles (UTC-8), with the bot in Turkish: his Sunday 20:40 is Monday 04:40 UTC, and
  his Monday ends on Tuesday at 08:00 UTC.
"""

import asyncio
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx
from asgi_lifespan import LifespanManager
from prometheus_client import REGISTRY
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from tests.conftest import make_settings
from tests.support.accounts import signed_in
from tests.support.lifters import SQUAT, add_rows
from tests.support.linked import link_chat
from tests.support.proposals import SUNDAY, add_proposal, sets_change, volume_reason
from tests.support.proposed import User, add_user, propose, propose_targets
from tests.support.telegram import (
    BOT_TOKEN,
    BOT_URL,
    TELEGRAM,
    SleepRecorder,
    error,
    ok,
    sent_messages,
)
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.entrypoints.worker.settings import WorkerSettings
from trainsync.integrations.telegram.client import TelegramApi, keyboard_markup
from trainsync.modules.chat.proposal_messages import proposal_message
from trainsync.modules.chat.repository import TelegramChatRepository
from trainsync.modules.coach.categories import Category
from trainsync.modules.coach.lines import SAVAGE_MAX
from trainsync.modules.coach.packs import PACKS, Messages, messages_for
from trainsync.modules.coach.voice import build_voice
from trainsync.modules.notifications.digest import DIGEST_CTX_KEY, DigestDeps, build_digest_deps
from trainsync.modules.notifications.models import Notification, NotificationKind
from trainsync.modules.notifications.proposals import proposal_tick, run_proposals
from trainsync.modules.nutrition.models import NutritionProfile
from trainsync.modules.proposals.approval import approve, reject
from trainsync.modules.proposals.models import Proposal, ProposalKind, ProposalSource
from trainsync.modules.proposals.repository import ProposalRepository
from trainsync.modules.proposals.schemas import ProposalOut
from trainsync.modules.training.models import ChangeSource
from trainsync.modules.training.repository import ProgramRepository

type Sessions = async_sessionmaker[AsyncSession]

AUCKLAND, LOS_ANGELES = ZoneInfo("Pacific/Auckland"), ZoneInfo("America/Los_Angeles")
MONDAY, TUESDAY = SUNDAY + timedelta(days=1), SUNDAY + timedelta(days=2)
WEB = "https://dash.example"
KIND = NotificationKind.PROPOSAL.value


def local(day: date, hour: int, minute: int = 0, zone: ZoneInfo = AUCKLAND) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=zone).astimezone(UTC)


# The first tick after the evening's first review, by each user's own clock.
EVENING = {"alice": local(SUNDAY, 20, 40), "bob": local(SUNDAY, 20, 40, LOS_ANGELES)}


@dataclass
class World:
    """Both users, and a worker whose Telegram is a stub."""

    sessionmaker: Sessions
    redis: Redis
    http: httpx.AsyncClient
    send: respx.Route
    alice: User
    bob: User
    now: datetime = EVENING["bob"]
    settings: dict[str, Any] = field(default_factory=dict)

    def deps(self) -> DigestDeps:
        values: dict[str, Any] = {
            "telegram_bot_token": BOT_TOKEN,
            "dashboard_public_url": WEB,
            "quiet_hours": "00:00-00:00",
            **self.settings,
        }
        settings = make_settings(**values)
        msg = messages_for(settings)
        api = TelegramApi(
            self.http,
            SecretStr(BOT_TOKEN),
            base_url=TELEGRAM,
            sleep=SleepRecorder(),
            max_attempts=2,
        )
        voice = build_voice(settings, self.redis, msg)
        return DigestDeps(
            self.sessionmaker, api, lambda: self.now, msg, settings, self.redis, voice
        )

    async def tick(self, now: datetime | None = None) -> dict[int, list[str]]:
        if now is not None:
            self.now = now
        return await run_proposals(self.deps())

    def sent(self, user: User | None = None) -> list[dict[str, Any]]:
        bodies = sent_messages(self.send)
        return bodies if user is None else [b for b in bodies if b["chat_id"] == user.chat]

    async def claims(self) -> set[tuple[int, int]]:
        async with self.sessionmaker() as session:
            rows = await session.execute(
                select(Notification.user_id, Notification.object_id).where(
                    Notification.kind == KIND
                )
            )
            return {(row.user_id, row.object_id) for row in rows}

    async def propose(
        self, user: User, *, source: ProposalSource = ProposalSource.RULES, **fields: Any
    ) -> int:
        return await propose(self.sessionmaker, user, source=source, **fields)

    async def propose_targets(self, user: User) -> int:
        return await propose_targets(self.sessionmaker, user)


@pytest.fixture
async def world(sessionmaker: Sessions, redis: Redis) -> AsyncIterator[World]:
    alice = await add_user(
        sessionmaker, "alice@example.com", AUCKLAND, 1001, 120, exercise=SQUAT, sets=3
    )
    bob = await add_user(sessionmaker, "bob@example.com", LOS_ANGELES, 1002, 115, lang="tr")
    async with httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=False) as mock:
            send = mock.post(f"{BOT_URL}/sendMessage").mock(return_value=ok({}))
            yield World(sessionmaker, redis, http, send, alice, bob)


# ---------------------------------------------------------------- once, to its own chat


async def test_each_proposal_goes_once_to_its_own_chat(world: World) -> None:
    ids = [
        (user.id, proposal)
        for user in (world.alice, world.bob)
        for proposal in (await world.propose(user), await world.propose_targets(user))
    ]
    # A claim of Bob's with the id of Alice's proposal, as no worker makes one: hers goes out.
    foreign = (world.bob.id, ids[0][1])
    await add_rows(
        world.sessionmaker, Notification(user_id=foreign[0], kind=KIND, object_id=foreign[1])
    )
    both = {world.alice.id: ["sent", "sent"], world.bob.id: ["sent", "sent"]}
    assert await world.tick() == both
    assert await world.tick(world.now + timedelta(minutes=5)) == {
        world.alice.id: [],
        world.bob.id: [],
    }
    for_program, for_targets = world.sent(world.alice)
    assert "• Back Squat, day 1: sets 3 → 4 (Chest: 5 sets a week)" in for_program["text"]
    assert "Protein a day: 120 g → 130 g" in for_targets["text"]
    for_program, for_targets = world.sent(world.bob)
    assert "• Bench Press, 1. gün: set 5 → 6 (Göğüs: haftada 5 set)" in for_program["text"]
    assert "Günlük protein: 115 g → 130 g" in for_targets["text"]
    assert len(world.sent()) == 4
    assert await world.claims() == {*ids, foreign}


async def test_two_users_with_the_same_target_get_one_message_each(world: World) -> None:
    """The proposal of one would stand for the other too: no target, height or program tells them
    apart, and nothing but the user's id keeps it from them."""
    carol = await add_user(world.sessionmaker, "carol@example.com", AUCKLAND, 1003, 115)
    own = {(user.id, await world.propose_targets(user)) for user in (world.bob, carol)}
    assert await world.tick() == {world.alice.id: [], world.bob.id: ["sent"], carol.id: ["sent"]}
    assert [len(world.sent(user)) for user in (world.alice, world.bob, carol)] == [0, 1, 1]
    assert await world.claims() == own


async def test_the_message_is_the_one_of_the_api_s_answer(
    world: World, integration_settings: Settings
) -> None:
    """Every number comes from what `GET /v1/proposals/{id}` answers the same user."""
    own = {
        "alice": [await world.propose(world.alice), await world.propose_targets(world.alice)],
        "bob": [await world.propose(world.bob), await world.propose_targets(world.bob)],
    }
    await world.tick()
    app = create_app(integration_settings)
    app.state.clock = lambda: world.now
    async with LifespanManager(app):
        for user, name, lang in ((world.alice, "alice", "en"), (world.bob, "bob", "tr")):
            async with signed_in(app, user.account) as api:
                answers = [(await api.get(f"/v1/proposals/{number}")) for number in own[name]]
            assert [answer.status_code for answer in answers] == [200, 200]
            msg = Messages(PACKS["neutral", lang])
            expected = [
                proposal_message(ProposalOut.model_validate(a.json()), msg, WEB, explain=False)
                for a in answers
            ]
            assert [(body["text"], body["reply_markup"]) for body in world.sent(user)] == [
                (reply.text, keyboard_markup(reply.keyboard)) for reply in expected
            ]


# ---------------------------------------------------------------- what is announced

type Step = Callable[[World], Awaitable[object]]


async def _decide(world: World, what: str, proposal_id: int) -> None:
    async with world.sessionmaker.begin() as session:
        if what == "approved":
            await approve(session, world.alice.id, proposal_id, None, world.now)
        else:
            await reject(session, world.alice.id, proposal_id, None, world.now)


async def _pending(world: World) -> None:
    await world.propose(world.alice)


async def _applied(world: World) -> None:
    made = await world.propose(world.alice)
    applied = {
        "status": "applied",
        "decided_at": world.now,
        "applied_version": 2,
        "applied_changes": [0],
    }
    async with world.sessionmaker.begin() as session:
        await session.execute(update(Proposal).where(Proposal.id == made).values(**applied))


async def _approved(world: World) -> None:
    await _decide(world, "approved", await world.propose(world.alice))


async def _rejected(world: World) -> None:
    await _decide(world, "rejected", await world.propose(world.alice))


async def _expired(world: World) -> None:
    await world.propose(world.alice)
    async with world.sessionmaker.begin() as session:
        proposals = ProposalRepository(session, world.alice.id)
        assert await proposals.expire(ProposalKind.PROGRAM, MONDAY, world.now) == 1


async def _program_changed(world: World) -> None:
    await world.propose(world.alice)
    content = world.alice.content.model_copy(update={"weeks": 12})
    async with world.sessionmaker.begin() as session:
        await ProgramRepository(session, world.alice.id).change(
            world.alice.program, content, source=ChangeSource.USER
        )


async def _another_program_active(world: World) -> None:
    await world.propose(world.alice)
    async with world.sessionmaker.begin() as session:
        programs = ProgramRepository(session, world.alice.id)
        other = next(p.id for p in await programs.all() if p.id != world.alice.program)
        await programs.activate(other)


async def _targets(world: World) -> None:
    await world.propose_targets(world.alice)


async def _target_changed(world: World) -> None:
    await world.propose_targets(world.alice)
    async with world.sessionmaker.begin() as session:
        await session.execute(
            update(NutritionProfile)
            .where(NutritionProfile.user_id == world.alice.id)
            .values(protein_target_g=121)
        )


async def _draft(world: World) -> None:
    await world.propose(world.alice, source=ProposalSource.LLM)


async def _of_the_sunday_before(world: World) -> None:
    await world.propose(world.alice, review_date=SUNDAY - timedelta(weeks=1))


@pytest.mark.parametrize(
    ("made", "sent"),
    [
        pytest.param(_pending, True, id="waiting"),
        pytest.param(_applied, True, id="applied by the review"),
        pytest.param(_targets, True, id="targets"),
        pytest.param(_approved, False, id="approved"),
        pytest.param(_rejected, False, id="rejected"),
        pytest.param(_expired, False, id="expired"),
        pytest.param(_program_changed, False, id="the program changed"),
        pytest.param(_target_changed, False, id="the target changed"),
        pytest.param(_another_program_active, False, id="another program is active"),
        pytest.param(_draft, False, id="a draft"),
        pytest.param(_of_the_sunday_before, False, id="of the Sunday before"),
    ],
)
async def test_what_still_stands_is_announced_and_nothing_else(
    world: World, made: Step, sent: bool
) -> None:
    """What is not sent is not claimed either. Bob's goes out beside it."""
    await made(world)
    await world.propose(world.bob)
    outcomes = await world.tick()
    assert outcomes == {world.alice.id: ["sent"] * sent, world.bob.id: ["sent"]}
    assert len(world.sent(world.alice)) == sent
    assert sum(user == world.alice.id for user, _ in await world.claims()) == sent


async def test_what_the_review_applied_is_told_without_buttons_to_decide(world: World) -> None:
    await _applied(world)
    await world.tick()
    (body,) = world.sent(world.alice)
    assert body["text"].startswith("Weekly review: small changes made to your program")
    assert body["reply_markup"] == {
        "inline_keyboard": [[{"text": "✏️ Review on web", "url": f"{WEB}/proposals"}]]
    }


# ---------------------------------------------------------------- when


@pytest.mark.parametrize(
    ("name", "in_utc"), [("alice", MONDAY), ("bob", TUESDAY)], ids=["Auckland", "Los Angeles"]
)
async def test_until_the_end_of_the_day_after_the_review(
    world: World, name: str, in_utc: date
) -> None:
    """By the user's own clock: Alice's Tuesday begins while it is Monday in UTC, and Bob's Monday
    ends when it is Tuesday there."""
    user: User = getattr(world, name)
    await world.propose(user)
    world.send.mock(return_value=error(400, "Bad Request: chat not found"))
    last = local(MONDAY, 23, 55, user.zone)
    assert last.date() == (last + timedelta(minutes=5)).date() == in_utc
    assert (await world.tick(last))[user.id] == ["failed"]
    assert (await world.tick(last + timedelta(minutes=5)))[user.id] == []
    world.send.mock(return_value=ok({}))
    assert (await world.tick(last))[user.id] == ["sent"]


async def test_quiet_hours_hold_it_until_they_end(world: World) -> None:
    """Each user's own: the defaults hold Alice's message until Monday at 07:00."""
    world.settings = {"quiet_hours": "23:00-07:00"}
    waiting = await world.propose(world.alice)
    night, morning = local(SUNDAY, 23, 40), local(MONDAY, 7)
    before = _metric("proposal_quiet")
    for moment in (night, local(MONDAY, 0, 5), morning - timedelta(minutes=5)):
        assert (await world.tick(moment))[world.alice.id] == ["quiet"]
    assert _metric("proposal_quiet") == before + 3
    assert await world.claims() == set()
    assert (await world.tick(morning))[world.alice.id] == ["sent"]
    assert await world.claims() == {(world.alice.id, waiting)}


@pytest.mark.parametrize("decision", ["approved", "rejected"])
async def test_what_is_decided_on_the_web_in_the_quiet_hours_is_never_sent(
    world: World, decision: str
) -> None:
    world.settings = {"quiet_hours": "23:00-07:00"}
    waiting = await world.propose(world.alice)
    assert (await world.tick(local(SUNDAY, 23, 40)))[world.alice.id] == ["quiet"]
    await _decide(world, decision, waiting)
    assert (await world.tick(local(MONDAY, 7)))[world.alice.id] == []
    assert world.sent() == []


async def test_a_chat_linked_on_the_day_after_gets_it(world: World, sessionmaker: Sessions) -> None:
    carol = await add_user(sessionmaker, "carol@example.com", AUCKLAND, 1003, 115)
    async with sessionmaker.begin() as session:
        assert await TelegramChatRepository(session).unlink_user(carol.id)
    await world.propose(carol)
    assert carol.id not in await world.tick(EVENING["alice"])
    await link_chat(sessionmaker, 1003, carol.id)
    assert (await world.tick(local(MONDAY, 12)))[carol.id] == ["sent"]


# ---------------------------------------------------------------- delivery


def _metric(outcome: str) -> float:
    labels = {"channel": "telegram", "outcome": outcome}
    return REGISTRY.get_sample_value("notifications_total", labels) or 0.0


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(error(400, "Bad Request: chat not found"), id="refused"),
        pytest.param(error(429, "Too Many Requests", retry_after=3), id="too many"),
        pytest.param(httpx.Response(502, text="bad gateway"), id="down"),
        pytest.param(httpx.ConnectError("no route"), id="not reached"),
    ],
)
async def test_a_definite_failure_is_tried_again_by_the_next_tick(
    world: World, answer: httpx.Response | Exception
) -> None:
    """The claim of one user is given back, and no other."""
    waiting = await world.propose(world.alice)
    foreign = (world.bob.id, waiting)
    await add_rows(
        world.sessionmaker, Notification(user_id=foreign[0], kind=KIND, object_id=waiting)
    )
    if isinstance(answer, Exception):
        world.send.mock(side_effect=answer)
    else:
        world.send.mock(return_value=answer)
    failed, sent = _metric("proposal_failed"), _metric("proposal_sent")
    with capture_logs() as logs:
        assert (await world.tick())[world.alice.id] == ["failed"]
    assert await world.claims() == {foreign}
    (line,) = [entry for entry in logs if entry["event"].startswith("proposal_")]
    assert line.pop("error")
    assert line == {
        "event": "proposal_send_failed",
        "log_level": "warning",
        "user_id": world.alice.id,
        "proposal_id": waiting,
    }
    world.send.mock(side_effect=None, return_value=ok({}))
    with capture_logs() as logs:
        assert (await world.tick())[world.alice.id] == ["sent"]
    assert [entry for entry in logs if entry["event"].startswith("proposal_")] == [
        {
            "event": "proposal_sent",
            "log_level": "info",
            "user_id": world.alice.id,
            "proposal_id": waiting,
            "kind": "program",
        }
    ]
    assert await world.claims() == {foreign, (world.alice.id, waiting)}
    assert (_metric("proposal_failed"), _metric("proposal_sent")) == (failed + 1, sent + 1)


async def test_an_unknown_outcome_is_not_tried_again(world: World) -> None:
    """Telegram may have shown the message: better none than two."""
    waiting = await world.propose(world.alice)
    world.send.mock(side_effect=httpx.ReadTimeout("no answer"))
    before = _metric("proposal_unknown")
    with capture_logs() as logs:
        assert (await world.tick())[world.alice.id] == ["unknown"]
    (line,) = [entry for entry in logs if entry["event"].startswith("proposal_")]
    assert line.pop("error")
    assert line == {
        "event": "proposal_delivery_unknown",
        "log_level": "warning",
        "user_id": world.alice.id,
        "proposal_id": waiting,
    }
    assert _metric("proposal_unknown") == before + 1
    world.send.mock(side_effect=None, return_value=ok({}))
    assert (await world.tick())[world.alice.id] == []
    assert await world.claims() == {(world.alice.id, waiting)}
    assert world.send.call_count == 1


async def test_a_worker_that_stops_between_claim_and_send_sends_nothing_twice(
    world: World,
) -> None:
    waiting = await world.propose(world.alice)
    claimed: list[set[tuple[int, int]]] = []

    async def stopped(request: httpx.Request) -> httpx.Response:
        claimed.append(await world.claims())  # committed before the send, seen by another session
        raise asyncio.CancelledError

    world.send.mock(side_effect=stopped)
    with pytest.raises(asyncio.CancelledError):
        await world.tick()
    assert claimed == [{(world.alice.id, waiting)}]
    world.send.mock(side_effect=None, return_value=ok({}))
    assert (await world.tick())[world.alice.id] == []
    assert await world.claims() == claimed[0]


async def test_two_ticks_at_once_send_one_message(world: World) -> None:
    """Both read it before either claims it: the claim decides."""
    await world.propose(world.alice)
    before = _metric("proposal_duplicate")
    read = asyncio.Barrier(2)
    real = ProposalRepository.to_announce

    async def together(self: ProposalRepository, first: date) -> list[Proposal]:
        rows = await real(self, first)
        if rows:
            await read.wait()
        return rows

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ProposalRepository, "to_announce", together)
        outcomes = await asyncio.gather(world.tick(), world.tick())
    assert Counter(o for tick in outcomes for o in tick[world.alice.id]) == {
        "sent": 1,
        "duplicate": 1,
    }
    assert len(world.sent(world.alice)) == 1
    assert _metric("proposal_duplicate") == before + 1


async def test_an_error_in_one_message_holds_back_no_other_one(world: World) -> None:
    """Neither the same user's, from the read of the row on, nor another user's (D3)."""
    broken = await world.propose(world.alice)
    async with world.sessionmaker.begin() as session:
        secret = [{"change": {"type": "unheard of", "after": 987.65}, "reason": 0, "minor": False}]
        await session.execute(update(Proposal).where(Proposal.id == broken).values(payload=secret))
    targets = await world.propose_targets(world.alice)
    of_bob = await world.propose(world.bob)
    with capture_logs() as logs:
        assert await world.tick() == {world.alice.id: ["error", "sent"], world.bob.id: ["sent"]}
    (line,) = [entry for entry in logs if entry["event"] == "proposal_message_failed"]
    assert line == {
        "event": "proposal_message_failed",
        "log_level": "error",
        "user_id": world.alice.id,
        "proposal_id": broken,
        "error": "ValidationError",
    }
    assert "987" not in str(logs)
    (body,) = world.sent(world.alice)
    assert body["text"].startswith("Weekly review: a proposal for your daily targets")
    assert len(world.sent(world.bob)) == 1
    assert await world.claims() == {(world.alice.id, targets), (world.bob.id, of_bob)}


async def test_an_error_before_a_user_s_messages_leaves_the_others_theirs(world: World) -> None:
    for user in (world.alice, world.bob):
        await world.propose(user)
    real = ProposalRepository.to_announce

    async def failing(self: ProposalRepository, first: date) -> list[Proposal]:
        rows = await real(self, first)
        if any(row.user_id == world.alice.id for row in rows):
            raise ConnectionError("value 987.65")
        return rows

    with pytest.MonkeyPatch.context() as patch, capture_logs() as logs:
        patch.setattr(ProposalRepository, "to_announce", failing)
        assert await world.tick() == {world.alice.id: ["error"], world.bob.id: ["sent"]}
    (line,) = [entry for entry in logs if entry["event"] == "proposal_message_failed"]
    assert line == {
        "event": "proposal_message_failed",
        "log_level": "error",
        "user_id": world.alice.id,
        "error": "ConnectionError",
    }


# ---------------------------------------------------------------- a chat that changes within a tick


def while_sending(world: World, change: Callable[[TelegramChatRepository], Awaitable[Any]]) -> None:
    """Somebody links or unlinks a chat while the next message is on its way."""

    async def changed(request: httpx.Request) -> httpx.Response:
        async with world.sessionmaker.begin() as session:
            await change(TelegramChatRepository(session))
        world.send.mock(side_effect=None, return_value=ok({}))
        return ok({})

    world.send.mock(side_effect=changed)


@pytest.mark.parametrize("to_carol", [True, False], ids=["it is Carol's now", "nobody's"])
async def test_a_chat_that_is_not_the_user_s_any_more_gets_nothing_of_theirs(
    world: World, to_carol: bool
) -> None:
    """J2: the tick reads its users once, and the message to Alice comes before Bob's. Nothing stays
    claimed, so Bob gets his in the chat that he links next."""
    carol = await add_user(world.sessionmaker, "carol@example.com", AUCKLAND, 1003, 115)
    of_alice, of_bob = [await world.propose_targets(user) for user in (world.alice, world.bob)]

    async def change(chats: TelegramChatRepository) -> None:
        if to_carol:
            await chats.link(world.bob.chat, carol.id, world.now)
        else:
            await chats.unlink_user(world.bob.id)

    while_sending(world, change)
    before = _metric("proposal_unlinked")
    assert await world.tick() == {
        world.alice.id: ["sent"],
        world.bob.id: ["unlinked"],
        carol.id: [],
    }
    assert [body["chat_id"] for body in world.sent()] == [world.alice.chat]
    assert await world.claims() == {(world.alice.id, of_alice)}
    assert _metric("proposal_unlinked") == before + 1

    await link_chat(world.sessionmaker, 1004, world.bob.id)
    assert (await world.tick())[world.bob.id] == ["sent"]
    assert [body["chat_id"] for body in world.sent()] == [world.alice.chat, 1004]
    assert await world.claims() == {(world.alice.id, of_alice), (world.bob.id, of_bob)}


async def test_who_moved_to_another_chat_within_the_tick_gets_it_there(world: World) -> None:
    for user in (world.alice, world.bob):
        await world.propose_targets(user)
    while_sending(world, lambda chats: chats.link(1004, world.bob.id, world.now))
    assert await world.tick() == {world.alice.id: ["sent"], world.bob.id: ["sent"]}
    assert [body["chat_id"] for body in world.sent()] == [world.alice.chat, 1004]


async def test_every_message_asks_anew_whose_chat_it_is(world: World) -> None:
    """Also the second one of the same user."""
    for_program, _ = await world.propose(world.alice), await world.propose_targets(world.alice)
    while_sending(world, lambda chats: chats.unlink_user(world.alice.id))
    assert (await world.tick())[world.alice.id] == ["sent", "unlinked"]
    assert len(world.sent()) == 1
    assert await world.claims() == {(world.alice.id, for_program)}


# ---------------------------------------------------------------- the opener of max profanity

LOW_ADHERENCE = {
    "rule": "low_adherence",
    "atomic": True,
    "weeks": [
        {"week_start": "2026-11-30", "planned": 4, "done": 2},
        {"week_start": "2026-12-07", "planned": 4, "done": 1},
    ],
    "action": "shorter_sessions",
    "days_per_week": 1,
}
VOLUME_CUT = {
    "rule": "goal_volume_cut",
    "atomic": False,
    "goal_id": 7,
    "trend_kg": 80.0,
    "target_kg": 75.0,
    "strength_change_pct": -5.9,
}


@pytest.mark.parametrize(
    ("reason", "opener"),
    [
        pytest.param(volume_reason(), True, id="a program"),
        pytest.param(LOW_ADHERENCE, False, id="few days"),
        pytest.param(VOLUME_CUT, False, id="a volume cut"),
        pytest.param(None, False, id="targets"),
    ],
)
async def test_max_profanity_stays_away_from_the_calm_messages(
    world: World, reason: dict[str, Any] | None, opener: bool
) -> None:
    world.settings = {
        "bot_tone": "hardcore",
        "bot_intensity": "savage",
        "bot_profanity": "max",
    }
    if reason is None:
        await world.propose_targets(world.alice)
    else:
        alice, change = world.alice, sets_change(SQUAT, 3, 2)
        await add_proposal(world.sessionmaker, alice.id, alice.program, [change], [reason])
    await world.tick()
    (body,) = world.sent(world.alice)
    first, _, rest = body["text"].partition("\n")
    assert (first in SAVAGE_MAX["en"][Category.MAX_OPENER]) is opener
    title = "Weekly review: a proposal for your daily targets"
    if reason is not None:
        title = "Weekly review. Here's what I'd change in your program"
    assert (rest if opener else body["text"]).startswith(title)


# ---------------------------------------------------------------- switches and the cron


async def test_who_turned_the_digests_off_gets_no_proposal(world: World) -> None:
    for user in (world.alice, world.bob):
        await world.propose(user)
    await link_chat(world.sessionmaker, 1001, world.alice.id, stats_digest_enabled=False)
    assert await world.tick() == {world.alice.id: ["disabled"], world.bob.id: ["sent"]}
    assert world.sent(world.alice) == []
    assert all(user == world.bob.id for user, _ in await world.claims())


@pytest.mark.parametrize(
    ("switch", "expected"), [(None, ["sent"]), (True, ["sent"]), (False, None)]
)
async def test_the_deployment_s_switch_of_the_digests_covers_them(
    world: World, switch: bool | None, expected: list[str] | None
) -> None:
    """Through the dependencies the worker builds, and the job it runs."""
    await world.propose(world.alice)
    settings = make_settings(
        telegram_bot_token=BOT_TOKEN,
        telegram_api_base_url=TELEGRAM,
        quiet_hours="00:00-00:00",
        stats_digest_enabled=switch,
    )
    deps = build_digest_deps(
        settings,
        world.sessionmaker,
        world.http,
        world.redis,
        lambda: world.now,
        SleepRecorder(),
        messages_for(settings),
    )
    outcomes = await proposal_tick({DIGEST_CTX_KEY: deps})
    assert outcomes.get(world.alice.id) == expected
    assert len(world.sent()) == (expected is not None)


@pytest.mark.parametrize("switch", [True, False], ids=["on", "off"])
async def test_a_program_s_proposal_can_be_explained_where_the_model_is_switched_on(
    world: World, switch: bool
) -> None:
    """The worker gets the switch without the key. With the button comes the notice of what
    goes to Anthropic; nothing leaves for targets, so theirs has neither."""
    world.settings = {"proposals_llm_enabled": switch}
    program, _ = await world.propose(world.alice), await world.propose_targets(world.alice)
    await world.tick(EVENING["alice"])
    data = [
        [
            button["callback_data"]
            for row in body["reply_markup"]["inline_keyboard"]
            for button in row
            if "callback_data" in button
        ]
        for body in world.sent(world.alice)
    ]
    explain = [f"pr:{program}:e"] if switch else []
    assert (data[0][2:], data[1][2:]) == (explain, [])
    assert ["Anthropic" in body["text"] for body in world.sent(world.alice)] == [switch, False]


def test_the_worker_looks_for_them_every_five_minutes() -> None:
    (job,) = [c for c in WorkerSettings.cron_jobs if c.name == "proposal_tick"]
    assert (job.coroutine, job.minute, job.hour) == (proposal_tick, set(range(0, 60, 5)), None)
    assert job.run_at_startup
