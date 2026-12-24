"""P9.9, ADR 0048: a press of "explain", from Telegram's update through the bot, Redis and the real
API to a scripted model. One press costs at most one paid request, and its text reaches only the
user who pressed.

Two users throughout (ADR 0035), with the same program and the same proposals: Alice, and Bob, whose
bot speaks Turkish.
"""

# Turkish words below: the dotless i (U+0131) is a letter here, not a confusable.
# ruff: noqa: RUF001

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable

import httpx
import pytest
import respx
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from tests.support.chat_links import ChatLinksApi
from tests.support.linked import link_chat
from tests.support.llm import FakeAnthropic, Slow, Turn, fails, says
from tests.support.pressed import BEFORE, World, finished, press, pressing
from tests.support.telegram import BOT_TOKEN, BOT_URL, TELEGRAM, error, ok
from trainsync.core.settings import Settings
from trainsync.entrypoints.bot import main as bot_main
from trainsync.modules.chat.repository import TelegramChatRepository

type Sessions = async_sessionmaker[AsyncSession]

EXPLAIN = "e"
DAY_S = 24 * 3600
WHY = "It goes from 5 to 6 sets a week."
WHY_TR = "Haftada 5 setten 6 sete çıkıyor."
SHOWN = (
    "Written by an AI model from the numbers of the proposal above. What counts are the app's own "
    f"reasons there.\n\n{WHY}"
)
SHOWN_TR = (
    "Bunu, yukarıdaki önerinin sayılarından bir yapay zekâ modeli yazdı. Geçerli olan, oradaki "
    f"uygulamanın kendi gerekçeleridir.\n\n{WHY_TR}"
)
ASKED, ASKED_TR = (
    "Asking for an explanation. It can take half a minute.",
    "Açıklama isteniyor. Yarım dakika sürebilir.",
)
ONCE = "Asked already: the text is on its way, or it was sent."
NO_ANSWER = "No explanation: the AI model gave no text that can be shown. Explain asks again."
GONE = (
    "This proposal is not there any more, or it belongs to another account than the one linked to "
    "this chat."
)


@pytest.fixture
async def world(sessionmaker: Sessions, integration_settings: Settings) -> AsyncIterator[World]:
    """The feature is on, with room for three calls a day."""
    settings = integration_settings.model_copy(
        update={
            "anthropic_api_key": SecretStr("sk-test"),
            "proposals_llm_enabled": True,
            "proposals_llm_daily_limit": 3,
        }
    )
    async with pressing(sessionmaker, settings) as made:
        yield made


def plays(
    world: World, *turns: Turn, meanwhile: Callable[[], Awaitable[None]] | None = None
) -> FakeAnthropic:
    fake = FakeAnthropic(*turns, meanwhile=meanwhile)
    world.app.state.llm = fake.model(world.settings)
    return fake


async def keys(world: World) -> dict[str, int]:
    """Every key of an explanation, with the seconds it still has."""
    redis: Redis = world.app.state.redis
    return {key.decode(): await redis.ttl(key) async for key in redis.scan_iter("bot:explained:*")}


def key(world: World) -> str:
    return f"bot:explained:{world.alice.id}:{world.ids[world.alice.id][0]}"


# ---------------------------------------------------------------- one paid request


async def test_a_text_comes_to_the_user_who_asked_and_changes_nothing(world: World) -> None:
    """Each in their own language, with a key of their own."""
    fake, bot = plays(world, says(WHY), says(WHY_TR)), world.bot()
    for user, toast, text in ((world.alice, ASKED, SHOWN), (world.bob, ASKED_TR, SHOWN_TR)):
        await bot.handle(press(user.chat, world.ids[user.id][0], EXPLAIN))
        assert world.toasts[-1] == toast
        await finished(bot)
        assert (world.sent[-1]["chat_id"], world.messages[-1]) == (user.chat, text)
        assert await world.stands(user) == BEFORE
    assert (len(fake.requests), len(world.messages), world.buttons_off) == (2, 2, 0)
    left = await keys(world)
    assert set(left) == {
        f"bot:explained:{user.id}:{world.ids[user.id][0]}" for user in (world.alice, world.bob)
    }
    assert all(7 * DAY_S < seconds <= 8 * DAY_S for seconds in left.values())


async def test_a_double_tap_and_an_update_delivered_again_ask_once(world: World) -> None:
    """The second press comes while the text is under way, the third after it, and the last two go
    to a process that remembers nothing: Telegram delivers the first one again, then a new one."""
    waiting = asyncio.Event()
    fake, bot = plays(world, says(WHY), meanwhile=waiting.wait), world.bot()
    program = world.ids[world.alice.id][0]
    await bot.handle(press(world.alice.chat, program, EXPLAIN, 500))
    await bot.handle(press(world.alice.chat, program, EXPLAIN, 501))
    under_way = await keys(world)
    assert 0 < under_way.pop(key(world)) <= 60
    assert (under_way, world.messages, world.toasts) == ({}, [], [ASKED, ONCE])
    waiting.set()
    await finished(bot)
    await bot.handle(press(world.alice.chat, program, EXPLAIN, 502))
    restarted = world.bot()
    for update_id in (500, 503):
        await restarted.handle(press(world.alice.chat, program, EXPLAIN, update_id))
    await finished(restarted)
    assert (world.messages, world.toasts) == ([SHOWN], [ASKED, *[ONCE] * 4])
    assert len(fake.requests) == 1


async def test_two_presses_at_once_ask_once(world: World) -> None:
    fake, program = plays(world, says(WHY)), world.ids[world.alice.id][0]
    bots = [world.bot(), world.bot()]
    await asyncio.gather(
        *(
            bot.handle(press(world.alice.chat, program, EXPLAIN, number))
            for number, bot in enumerate(bots, start=500)
        )
    )
    for bot in bots:
        await finished(bot)
    assert (world.messages, sorted(world.toasts)) == ([SHOWN], [ONCE, ASKED])
    assert len(fake.requests) == 1


async def test_after_a_failure_the_next_press_asks_again(world: World) -> None:
    """A number that was not sent: the text is paid for and not shown."""
    fake, bot = plays(world, says("It goes to 99 sets a week."), says(WHY)), world.bot()
    program = world.ids[world.alice.id][0]
    await bot.handle(press(world.alice.chat, program, EXPLAIN, 500))
    await finished(bot)
    assert (world.messages, await keys(world), len(fake.requests)) == ([NO_ANSWER], {}, 1)
    await bot.handle(press(world.alice.chat, program, EXPLAIN, 501))
    await finished(bot)
    assert (world.messages, world.toasts) == ([NO_ANSWER, SHOWN], [ASKED, ASKED])
    assert len(fake.requests) == 2


async def test_a_text_that_telegram_does_not_take_can_be_asked_for_again(world: World) -> None:
    fake, bot = plays(world, says(WHY)), world.bot()
    program = world.ids[world.alice.id][0]
    world.telegram["sendMessage"].mock(side_effect=[error(400, "Bad Request"), ok({})])
    await bot.handle(press(world.alice.chat, program, EXPLAIN, 500))
    await finished(bot)
    assert (await keys(world), len(fake.requests)) == ({}, 1)
    await bot.handle(press(world.alice.chat, program, EXPLAIN, 501))
    await finished(bot)
    assert (world.toasts, len(fake.requests)) == ([ASKED, ASKED], 2)
    assert set(await keys(world)) == {key(world)}


# ---------------------------------------------------------------- what the API refuses


@pytest.mark.parametrize(
    ("limit", "switch_key", "turn", "timeout_s", "text", "outcome"),
    [
        pytest.param(
            0,
            "sk-test",
            says(WHY),
            25.0,
            "No explanation: today's AI drafts and explanations are used up. The count starts "
            "again tomorrow.",
            "llm_daily_limit",
            id="the day's calls are used up",
        ),
        pytest.param(
            3,
            "",
            says(WHY),
            25.0,
            "Explanations are off on this server.",
            "llm_disabled",
            id="the switch without a key",
        ),
        pytest.param(
            3,
            "sk-test",
            Slow(says(WHY)),
            0.0,
            "No explanation: the AI model did not answer in time. Explain asks again.",
            "llm_timeout",
            id="too slow",
        ),
        pytest.param(
            3,
            "sk-test",
            fails(401, "authentication_error"),
            25.0,
            "No explanation: the AI provider gave no answer. Try again later.",
            "llm_unavailable",
            id="the key is refused",
        ),
        pytest.param(
            3,
            "sk-test",
            says("", stop_reason="refusal"),
            25.0,
            NO_ANSWER,
            "llm_no_answer",
            id="the model declines",
        ),
    ],
)
async def test_each_refusal_of_the_route_has_its_sentence(
    world: World,
    limit: int,
    switch_key: str,
    turn: Turn,
    timeout_s: float,
    text: str,
    outcome: str,
) -> None:
    world.app.state.settings = world.settings.model_copy(
        update={"proposals_llm_daily_limit": limit, "anthropic_api_key": SecretStr(switch_key)}
    )
    fake = FakeAnthropic(turn)
    world.app.state.llm = fake.model(world.settings, timeout_s=timeout_s)
    bot, program = world.bot(), world.ids[world.alice.id][0]
    with capture_logs() as logs:
        await bot.handle(press(world.alice.chat, program, EXPLAIN))
        await finished(bot)
    assert (world.messages, world.buttons_off) == ([text], 0)
    assert await keys(world) == {}
    assert [entry["outcome"] for entry in logs if entry["event"] == "bot_proposal"] == [outcome]
    if outcome in {"llm_daily_limit", "llm_disabled"}:
        assert fake.requests == []


async def test_another_user_s_proposal_is_not_explained(world: World) -> None:
    """Nothing of Bob's leaves for Alice's press, and his own press is not used up by hers."""
    fake, bot = plays(world, says(WHY_TR)), world.bot()
    of_bob = world.ids[world.bob.id][0]
    await bot.handle(press(world.alice.chat, of_bob, EXPLAIN, 500))
    await finished(bot)
    assert (world.messages, len(fake.requests), await keys(world)) == ([GONE], 0, {})
    await bot.handle(press(world.bob.chat, of_bob, EXPLAIN, 501))
    await finished(bot)
    assert (world.messages[1:], len(fake.requests)) == ([SHOWN_TR], 1)


# ---------------------------------------------------------------- whose chat it is by then


async def _linked_to_bob(world: World) -> None:
    await link_chat(world.sessionmaker, world.alice.chat, world.bob.id)


async def _unlinked(world: World) -> None:
    async with world.sessionmaker.begin() as session:
        assert await TelegramChatRepository(session).unlink_user(world.alice.id)


@pytest.mark.parametrize("turn", [says(WHY), says("It goes to 99 sets.")], ids=["text", "refusal"])
@pytest.mark.parametrize("change", [_linked_to_bob, _unlinked], ids=["Bob's by now", "nobody's"])
async def test_nothing_is_sent_to_a_chat_that_is_not_the_user_s_any_more(
    world: World, change: Callable[[World], Awaitable[None]], turn: Turn
) -> None:
    """The chat changes hands while the model writes about what Alice lifted."""
    fake = plays(world, turn, meanwhile=lambda: change(world))
    bot = world.bot()
    with capture_logs() as logs:
        await bot.handle(press(world.alice.chat, world.ids[world.alice.id][0], EXPLAIN))
        await finished(bot)
    assert (len(fake.requests), world.toasts, world.messages) == (1, [ASKED], [])
    assert await keys(world) == {}
    changed = [entry for entry in logs if entry["event"] == "bot_chat_changed"]
    assert changed == [
        {"event": "bot_chat_changed", "log_level": "info", "chat_id": world.alice.chat}
    ]


# ---------------------------------------------------------------- the end of the process


async def test_a_bot_that_stops_gives_back_what_it_asked_for(
    integration_settings: Settings, redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real process around a stubbed API: the explanation that still waits is cancelled while
    the HTTP client is open and Redis can take the key back."""
    stop, clients = asyncio.Event(), list[httpx.AsyncClient]()
    seen: list[tuple[int, bool]] = []
    build = bot_main.build_http_client

    def kept(settings: Settings) -> httpx.AsyncClient:
        clients.append(build(settings))
        return clients[-1]

    async def never(request: httpx.Request) -> httpx.Response:
        under_way = await redis.exists("bot:explained:7:12")
        stop.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            seen.append((under_way, clients[0].is_closed))
            raise
        raise AssertionError("unreachable")

    monkeypatch.setattr(bot_main, "build_http_client", kept)
    settings = integration_settings.model_copy(
        update={
            "telegram_bot_token": SecretStr(BOT_TOKEN),
            "telegram_api_base_url": TELEGRAM,
            "bot_api_base_url": "http://api",
            "bot_metrics_port": 0,
        }
    )
    pressed = press(42, 12, EXPLAIN).model_dump(mode="json")

    async def updates(request: httpx.Request) -> httpx.Response:
        if "offset" not in request.url.params:
            return ok([pressed])
        await asyncio.Event().wait()  # a long poll without an update
        raise AssertionError("unreachable")

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BOT_URL}/getUpdates").mock(side_effect=updates)
        send = router.post(f"{BOT_URL}/sendMessage").mock(return_value=ok({}))
        router.post(f"{BOT_URL}/answerCallbackQuery").mock(return_value=ok())
        ChatLinksApi().link(42, 7).install(router, "http://api")
        router.post("http://api/v1/proposals/12/explanation").mock(side_effect=never)
        async with asyncio.timeout(20):
            await bot_main.run(settings, stop)
    assert seen == [(1, False)]
    assert (send.call_count, await redis.exists("bot:explained:7:12")) == (0, 0)
