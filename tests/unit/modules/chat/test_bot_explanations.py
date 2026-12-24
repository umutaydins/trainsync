"""P9.9, ADR 0048: a press of "explain" under a proposal, against the fake Telegram API and a
stubbed trainsync API (both respx). The press is answered at once and the text comes later, beside
the bot's loop. With the real API, Redis and a scripted model:
tests/integration/modules/chat/test_proposal_explanations.py."""

# Turkish words below: the dotless i (U+0131) is a letter here, not a confusable.
# ruff: noqa: RUF001

import asyncio
import json
import random
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr
from structlog.testing import capture_logs

from tests.conftest import make_settings
from tests.support.chat_links import ChatLinksApi
from tests.support.pressed import finished
from tests.support.state import MemoryStateStore
from tests.support.telegram import (
    BOT_TOKEN,
    BOT_URL,
    TELEGRAM,
    SleepRecorder,
    error,
    message_update,
    ok,
)
from trainsync.core.http import build_http_client
from trainsync.core.settings import BotLang
from trainsync.entrypoints.bot.dispatcher import Commands, Dispatcher
from trainsync.entrypoints.bot.polling import Poller
from trainsync.integrations.telegram.client import TelegramApi, Update
from trainsync.modules.chat.links import ChatLinks
from trainsync.modules.chat.proposals import ProposalFeature
from trainsync.modules.chat.read_api import ReadApi
from trainsync.modules.coach.lines import MemoryRecentStore, load_pack
from trainsync.modules.coach.mode import CoachMode, MemorySoftModeStore
from trainsync.modules.coach.packs import PACKS, Key, Messages, NeutralKey
from trainsync.modules.coach.voice import CoachVoice

NOW = datetime(2026, 12, 13, 18, 5, tzinfo=UTC)
API = "http://trainsync-api"
CHAT, USER, OTHER_CHAT, OTHER, ID = 42, 7, 43, 8, 12
KEY = f"bot:explained:{USER}:{ID}"
WHY = "Bench Press stayed at 80 kg. {It} goes to 72.5 kg."
ASKED = {
    "en": "Asking for an explanation. It can take half a minute.",
    "tr": "Açıklama isteniyor. Yarım dakika sürebilir.",
}
SHOWN = {
    "en": "Written by an AI model from the numbers of the proposal above. What counts are the "
    f"app's own reasons there.\n\n{WHY}",
    "tr": "Bunu, yukarıdaki önerinin sayılarından bir yapay zekâ modeli yazdı. Geçerli olan, "
    f"oradaki uygulamanın kendi gerekçeleridir.\n\n{WHY}",
}
ONCE = {
    "en": "Asked already: the text is on its way, or it was sent.",
    "tr": "Zaten soruldu: metin yolda ya da gönderildi.",
}


def explained(text: str = WHY, lang: BotLang = "en") -> httpx.Response:
    return httpx.Response(200, json={"text": text, "lang": lang, "source": "llm"})


def refusal(status: int, detail: Any) -> httpx.Response:
    return httpx.Response(status, json={"detail": detail})


def press(action: str = "e", update_id: int = 1, chat: int = CHAT) -> Update:
    query = {
        "id": f"cq-{update_id}",
        "data": f"pr:{ID}:{action}",
        "message": {"message_id": 70, "chat": {"id": chat}},
    }
    return Update.model_validate({"update_id": update_id, "callback_query": query})


def message(chat: int, text: str, update_id: int = 2) -> Update:
    return Update.model_validate(message_update(update_id, chat, text))


class Bot:
    """The bot as its process builds it, for two linked users, with the proposals' buttons alone."""

    def __init__(
        self, http: httpx.AsyncClient, router: respx.MockRouter, *, max_profanity: bool = False
    ) -> None:
        self.router = router
        self.store = MemoryStateStore()
        self.msg = Messages(
            PACKS["hardcore" if max_profanity else "neutral", "en"], random.Random(1), packs=PACKS
        )
        voice = CoachVoice(
            msg=self.msg,
            mode=CoachMode(configured=max_profanity, soft=MemorySoftModeStore()),
            pack=load_pack(None, "en"),
            recent=MemoryRecentStore(),
            rng=random.Random(2),
            profanity="max" if max_profanity else "roast",
        )
        api = ReadApi(http, API, SecretStr("bot-key"))
        self.telegram = TelegramApi(
            http, SecretStr(BOT_TOKEN), base_url=TELEGRAM, sleep=SleepRecorder()
        )
        self.dispatcher = Dispatcher(
            self.telegram,
            Commands(api, lambda: NOW, self.msg),
            ChatLinks(api, lambda: NOW, ttl_s=60),
            self.msg,
            features=[ProposalFeature(api, self.store, self.msg)],
            voice=voice,
        )

    async def press(self, update_id: int = 1) -> None:
        """And wait for what it started."""
        await self.dispatcher.handle(press(update_id=update_id))
        await finished(self.dispatcher)

    def _bodies(self, name: str) -> list[dict[str, Any]]:
        return [json.loads(call.request.content) for call in self.router[name].calls]

    @property
    def toasts(self) -> list[str]:
        return [body.get("text", "") for body in self._bodies("answer")]

    @property
    def messages(self) -> list[tuple[int, str]]:
        return [(body["chat_id"], body["text"]) for body in self._bodies("send")]


@pytest.fixture
def links() -> ChatLinksApi:
    return ChatLinksApi().link(CHAT, USER).link(OTHER_CHAT, OTHER)


@pytest.fixture
def router(links: ChatLinksApi) -> Iterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as mock:
        mock.post(f"{BOT_URL}/sendMessage", name="send").mock(return_value=ok({}))
        mock.post(f"{BOT_URL}/answerCallbackQuery", name="answer").mock(return_value=ok())
        mock.post(f"{BOT_URL}/editMessageReplyMarkup", name="edit").mock(return_value=ok())
        links.install(mock, API)
        path = f"{API}/v1/proposals/{ID}"
        mock.post(f"{path}/explanation", name="explain").mock(return_value=explained())
        mock.post(f"{path}/reject", name="reject").mock(return_value=refusal(404, "not found"))
        yield mock


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with build_http_client(make_settings()) as client:
        yield client


def of(logs: list[Any], *events: str) -> list[dict[str, Any]]:
    return [dict(entry) for entry in logs if entry["event"] in events]


WENT_WRONG = ("bot_read_api_failed", "bot_reply_failed", "bot_later_failed", "bot_chat_changed")


def line(outcome: str) -> dict[str, Any]:
    ids = {"user_id": USER, "proposal_id": ID}
    return {"event": "bot_proposal", "log_level": "info", **ids, "outcome": outcome}


# ---------------------------------------------------------------- a text


@pytest.mark.parametrize("lang", ["en", "tr"])
async def test_the_press_is_answered_at_once_and_the_text_comes_later(
    http: httpx.AsyncClient, router: respx.MockRouter, links: ChatLinksApi, lang: BotLang
) -> None:
    waiting = asyncio.Event()

    async def slowly(request: httpx.Request) -> httpx.Response:
        await waiting.wait()
        return explained(lang=lang)

    router["explain"].mock(side_effect=slowly)
    links.link(CHAT, USER, lang=lang)
    bot = Bot(http, router)
    with capture_logs() as logs:
        async with asyncio.timeout(5):
            await bot.dispatcher.handle(press())
        assert (bot.toasts, bot.messages) == ([ASKED[lang]], [])
        assert bot.store.ttls == {KEY: 60}
        waiting.set()
        await finished(bot.dispatcher)
    assert bot.messages == [(CHAT, SHOWN[lang])]
    assert bot.store.ttls == {KEY: 8 * 24 * 3600}
    # The proposal still waits for its answer, so its buttons stay.
    assert router["edit"].call_count == 0
    assert of(logs, "bot_proposal") == [line("explained")]
    assert [entry["outcome"] for entry in of(logs, "bot_update")] == ["ok"]
    assert not any("80 kg" in str(entry) or "Bench" in str(entry) for entry in logs)
    (call,) = router["explain"].calls
    assert (call.request.headers["X-Acting-User"], call.request.content) == (str(USER), b"")


@pytest.mark.parametrize("lang", ["en", "tr"])
async def test_a_second_press_asks_nothing(
    http: httpx.AsyncClient, router: respx.MockRouter, links: ChatLinksApi, lang: BotLang
) -> None:
    links.link(CHAT, USER, lang=lang)
    bot = Bot(http, router)
    for update_id in (1, 1, 2):
        await bot.press(update_id)
    assert bot.toasts == [ASKED[lang], ONCE[lang], ONCE[lang]]
    assert (len(bot.messages), router["explain"].call_count) == (1, 1)
    assert all(len(text) <= 200 for text in bot.toasts)


async def test_only_the_explanation_waits_longer_than_every_other_call(
    http: httpx.AsyncClient, router: respx.MockRouter
) -> None:
    """The API gives the model 25 seconds."""
    bot = Bot(http, router)
    await bot.press()
    await bot.dispatcher.handle(press("r", 2))
    reads = {
        call.request.url.path.rpartition("/")[2]: call.request.extensions["timeout"]["read"]
        for call in router.calls
        if call.request.url.host == "trainsync-api"
    }
    assert reads == {"explanation": 30.0, "reject": 10.0, str(CHAT): 10.0}


# ---------------------------------------------------------------- beside the loop


async def test_everybody_else_is_answered_while_a_text_is_under_way(
    http: httpx.AsyncClient, router: respx.MockRouter, links: ChatLinksApi
) -> None:
    """The text goes on as the user who pressed, in their language, though another user's update
    came in between."""
    answered = asyncio.Event()

    async def after_the_other(request: httpx.Request) -> httpx.Response:
        await answered.wait()
        return explained(lang="tr")

    def sent(request: httpx.Request) -> httpx.Response:
        answered.set()
        return ok({})

    router["explain"].mock(side_effect=after_the_other)
    router["send"].mock(side_effect=sent)
    links.link(CHAT, USER, lang="tr")
    bot = Bot(http, router)
    with capture_logs() as logs:
        async with asyncio.timeout(5):  # red instead of two that wait for each other
            await Poller(bot.telegram, bot.dispatcher).handle(
                [press(), message(OTHER_CHAT, "/help")]
            )
        await finished(bot.dispatcher)
    assert bot.messages == [(OTHER_CHAT, bot.msg.help()), (CHAT, SHOWN["tr"])]
    assert router["explain"].calls.last.request.headers["X-Acting-User"] == str(USER)
    assert of(logs, "bot_proposal") == [line("explained")]


async def test_a_flood_limit_on_another_reply_leaves_the_text_under_way(
    http: httpx.AsyncClient, router: respx.MockRouter
) -> None:
    """J1: it ended the process, which gave the key back, and Telegram delivered the press again to
    the next one: one more paid request at each start while the limit lasted."""
    refused = asyncio.Event()

    async def after_the_other(request: httpx.Request) -> httpx.Response:
        await refused.wait()
        return explained()

    def limited(request: httpx.Request) -> httpx.Response:
        if json.loads(request.content)["chat_id"] == CHAT:
            return ok({})
        refused.set()
        return error(429, "Too Many Requests", retry_after=3)

    router["explain"].mock(side_effect=after_the_other)
    router["send"].mock(side_effect=limited)
    bot = Bot(http, router)
    with capture_logs() as logs:
        async with asyncio.timeout(5):  # red instead of two that wait for each other
            await Poller(bot.telegram, bot.dispatcher).handle(
                [press(), message(OTHER_CHAT, "/help")]
            )
        await finished(bot.dispatcher)
    assert [entry["chat_id"] for entry in of(logs, *WENT_WRONG)] == [OTHER_CHAT]
    assert bot.messages[-1] == (CHAT, SHOWN["en"])
    assert router["explain"].call_count == 1
    assert bot.store.ttls == {KEY: 8 * 24 * 3600}


async def test_its_question_whose_chat_it_is_overwrites_no_newer_answer(
    http: httpx.AsyncClient, router: respx.MockRouter
) -> None:
    """The API has said "the user's" when `/unlink` goes through, and that answer arrives after it:
    the chat stays nobody's, also within the minute for which the bot remembers an answer."""
    asked, unlinked = asyncio.Event(), asyncio.Event()

    class Late(ChatLinksApi):
        async def get(self, request: httpx.Request, chat_id: str) -> httpx.Response:  # type: ignore[override]
            answer = super().get(request, chat_id)
            if router["explain"].call_count and not asked.is_set():
                asked.set()
                await unlinked.wait()
            return answer

    links = Late().link(CHAT, USER)
    links.install(router, API)
    bot = Bot(http, router)
    async with asyncio.timeout(5):
        await bot.dispatcher.handle(press())
        await asked.wait()
        await bot.dispatcher.handle(message(CHAT, "/unlink", 2))
        unlinked.set()
        await finished(bot.dispatcher)
        await bot.dispatcher.handle(message(CHAT, "/help", 3))
    assert links.chats == {}
    _, _, (_, last) = bot.messages
    assert last == bot.msg.neutral(NeutralKey.LINK_HINT, url="")


# ---------------------------------------------------------------- none

REFUSALS = [
    pytest.param(
        refusal(429, "llm_daily_limit"),
        "llm_daily_limit",
        "No explanation: today's AI drafts and explanations are used up. The count starts again "
        "tomorrow.",
        "Açıklama yok: bugünkü yapay zekâ taslakları ve açıklamaları bitti. Sayım yarın yeniden "
        "başlar.",
        id="the day's calls are used up",
    ),
    pytest.param(
        refusal(503, "llm_timeout"),
        "llm_timeout",
        "No explanation: the AI model did not answer in time. Explain asks again.",
        "Açıklama yok: yapay zekâ modeli zamanında cevap vermedi. Açıkla yeniden sorar.",
        id="too slow",
    ),
    pytest.param(
        refusal(503, "llm_unavailable"),
        "llm_unavailable",
        "No explanation: the AI provider gave no answer. Try again later.",
        "Açıklama yok: yapay zekâ sağlayıcısı cevap vermedi. Daha sonra dene.",
        id="the provider gave none",
    ),
    pytest.param(
        refusal(503, "llm_no_answer"),
        "llm_no_answer",
        "No explanation: the AI model gave no text that can be shown. Explain asks again.",
        "Açıklama yok: yapay zekâ modeli gösterilebilecek bir metin vermedi. Açıkla yeniden sorar.",
        id="no text to show",
    ),
    pytest.param(
        refusal(404, "llm_disabled"),
        "llm_disabled",
        "Explanations are off on this server.",
        "Bu sunucuda açıklamalar kapalı.",
        id="switched off",
    ),
    pytest.param(
        refusal(404, "proposal not found"),
        "gone",
        "This proposal is not there any more, or it belongs to another account than the one linked "
        "to this chat.",
        "Bu öneri artık yok ya da bu sohbete bağlı hesaba ait değil.",
        id="gone",
    ),
]


@pytest.mark.parametrize("lang", ["en", "tr"])
@pytest.mark.parametrize(("answer", "outcome", "english", "turkish"), REFUSALS)
async def test_each_refusal_has_its_sentence_and_the_next_press_asks_again(
    http: httpx.AsyncClient,
    router: respx.MockRouter,
    links: ChatLinksApi,
    lang: BotLang,
    answer: httpx.Response,
    outcome: str,
    english: str,
    turkish: str,
) -> None:
    """Two of the sentences say that another press asks again: it does, from the moment they are
    read."""
    links.link(CHAT, USER, lang=lang)
    bot = Bot(http, router)
    keys: list[set[str]] = []

    def sent(request: httpx.Request) -> httpx.Response:
        keys.append(set(bot.store.values))
        return ok({})

    router["send"].mock(side_effect=sent)
    router["explain"].mock(side_effect=[answer, explained(lang=lang)])
    with capture_logs() as logs:
        await bot.press(1)
    text = turkish if lang == "tr" else english
    assert (bot.messages, keys) == ([(CHAT, text)], [set()])
    assert of(logs, "bot_proposal", *WENT_WRONG) == [line(outcome)]
    assert router["edit"].call_count == 0
    await bot.press(2)
    assert bot.messages[1:] == [(CHAT, SHOWN[lang])]


NOT_REACHED = [
    pytest.param(httpx.Response(503, text="<html>down</html>"), id="a gateway's page"),
    pytest.param(httpx.Response(500, json={"detail": "internal"}), id="an error of the API"),
    pytest.param(refusal(401, "sign in or send a valid API key"), id="not let in"),
    pytest.param(httpx.ReadTimeout("no answer"), id="no answer in time"),
    pytest.param(httpx.ConnectError("no route"), id="not reached"),
]


def gives(route: respx.Route, answer: httpx.Response | Exception) -> None:
    if isinstance(answer, Exception):
        route.mock(side_effect=answer)
    else:
        route.mock(return_value=answer)


@pytest.mark.parametrize("whole", [False, True], ids=["this call alone", "every call"])
@pytest.mark.parametrize("answer", NOT_REACHED)
async def test_an_api_that_is_not_reached_is_said_once(
    http: httpx.AsyncClient,
    router: respx.MockRouter,
    links: ChatLinksApi,
    answer: httpx.Response | Exception,
    whole: bool,
) -> None:
    """Also where it cannot say any more whose chat it is: the line is about nobody."""
    gives(router["explain"], answer)
    bot = Bot(http, router)
    with capture_logs() as logs:
        await bot.dispatcher.handle(press())
        links.down = whole
        await finished(bot.dispatcher)
    assert bot.messages == [(CHAT, bot.msg(Key.API_DOWN))]
    (failed,) = of(logs, "bot_proposal", *WENT_WRONG)
    assert (failed["event"], failed["log_level"]) == ("bot_read_api_failed", "warning")
    assert (failed["chat_id"], bot.store.values) == (CHAT, {})


@pytest.mark.parametrize(
    "answer", [explained(), refusal(503, "llm_timeout")], ids=["a text", "a refusal"]
)
async def test_nothing_of_the_user_s_is_sent_where_the_api_cannot_say_whose_chat_it_is(
    http: httpx.AsyncClient,
    router: respx.MockRouter,
    links: ChatLinksApi,
    answer: httpx.Response,
) -> None:
    def goes_down(request: httpx.Request) -> httpx.Response:
        links.down = True
        return answer

    router["explain"].mock(side_effect=goes_down)
    bot = Bot(http, router)
    with capture_logs() as logs:
        await bot.press()
    assert bot.messages == [(CHAT, bot.msg(Key.API_DOWN))]
    assert len(of(logs, *WENT_WRONG)) == 1
    assert bot.store.values == {}


@pytest.mark.parametrize("owner", [OTHER, None], ids=["another user's", "nobody's"])
@pytest.mark.parametrize(
    "answer",
    [explained(), refusal(503, "llm_timeout"), httpx.Response(502)],
    ids=["a text", "a refusal", "an API that is down"],
)
async def test_a_chat_that_changed_hands_gets_nothing(
    http: httpx.AsyncClient,
    router: respx.MockRouter,
    links: ChatLinksApi,
    answer: httpx.Response,
    owner: int | None,
) -> None:
    def changes(request: httpx.Request) -> httpx.Response:
        del links.chats[CHAT]
        if owner is not None:
            links.link(CHAT, owner)
        return answer

    router["explain"].mock(side_effect=changes)
    bot = Bot(http, router)
    with capture_logs() as logs:
        await bot.press()
    assert (bot.messages, bot.store.values) == ([], {})
    assert of(logs, "bot_chat_changed") == [
        {"event": "bot_chat_changed", "log_level": "info", "chat_id": CHAT}
    ]


# ---------------------------------------------------------------- what goes wrong ends in a line

TELEGRAM_ERRORS = [
    pytest.param(error(403, "Forbidden: bot was blocked by the user"), id="blocked"),
    pytest.param(error(429, "Too Many Requests", retry_after=3), id="a flood limit"),
    pytest.param(httpx.Response(502, text="bad gateway"), id="down"),
    pytest.param(httpx.ReadTimeout("no answer"), id="no answer"),
]


@pytest.mark.parametrize("refused", TELEGRAM_ERRORS)
@pytest.mark.parametrize(
    ("answer", "before"),
    [
        pytest.param(explained(), [], id="a text"),
        pytest.param(refusal(503, "llm_timeout"), ["llm_timeout"], id="a refusal"),
    ],
)
async def test_what_telegram_does_not_take_ends_in_one_line_and_can_be_asked_again(
    http: httpx.AsyncClient,
    router: respx.MockRouter,
    refused: httpx.Response | Exception,
    answer: httpx.Response,
    before: list[str],
) -> None:
    gives(router["send"], refused)
    router["explain"].mock(return_value=answer)
    bot = Bot(http, router)
    with capture_logs() as logs:
        await bot.press(1)
    assert [entry["outcome"] for entry in of(logs, "bot_proposal")] == before
    (failed,) = of(logs, *WENT_WRONG)
    assert (failed["event"], failed["log_level"]) == ("bot_reply_failed", "warning")
    assert "80 kg" not in str(logs)
    assert bot.store.values == {}

    router["send"].mock(return_value=ok({}))
    router["send"].reset()
    router["explain"].mock(return_value=explained())
    await bot.press(2)
    assert bot.messages == [(CHAT, SHOWN["en"])]


async def test_a_flood_limit_on_the_line_about_the_api_ends_in_a_line_too(
    http: httpx.AsyncClient, router: respx.MockRouter, links: ChatLinksApi
) -> None:
    gives(router["send"], error(429, "Too Many Requests", retry_after=3))
    gives(router["explain"], httpx.ConnectError("no route"))
    bot = Bot(http, router)
    with capture_logs() as logs:
        await bot.dispatcher.handle(press())
        links.down = True
        await finished(bot.dispatcher)
    assert [entry["event"] for entry in of(logs, *WENT_WRONG)] == [
        "bot_read_api_failed",
        "bot_reply_failed",
    ]


async def test_an_error_nobody_expected_ends_in_a_line_with_its_type_alone(
    http: httpx.AsyncClient, router: respx.MockRouter
) -> None:
    """An answer of another form: the text of that error holds what the answer said."""
    router["explain"].mock(return_value=httpx.Response(200, json={"why": WHY}))
    bot = Bot(http, router)
    with capture_logs() as logs:
        await bot.press()
    assert of(logs, "bot_proposal", *WENT_WRONG) == [
        {
            "event": "bot_later_failed",
            "log_level": "error",
            "chat_id": CHAT,
            "error": "ValidationError",
        }
    ]
    assert (bot.messages, bot.store.values) == ([], {})


# ---------------------------------------------------------------- the end of the process


@pytest.mark.parametrize("begun", [True, False], ids=["under way", "not begun"])
async def test_a_shutdown_ends_what_is_under_way_and_gives_its_key_back(
    http: httpx.AsyncClient, router: respx.MockRouter, begun: bool
) -> None:
    """Not begun: the signal came while the press was handled, and Telegram will deliver it again
    to the next process."""
    under_way = asyncio.Event()

    async def never(request: httpx.Request) -> httpx.Response:
        under_way.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    router["explain"].mock(side_effect=never)
    bot = Bot(http, router)
    async with asyncio.timeout(5):
        await bot.dispatcher.handle(press())
        assert set(bot.store.values) == {KEY}
        if begun:
            await under_way.wait()
        await bot.dispatcher.close()
    assert (bot.messages, bot.store.values) == ([], {})
    assert bot.dispatcher._beside == set()


async def test_a_shutdown_with_nothing_under_way_ends_at_once(
    http: httpx.AsyncClient, router: respx.MockRouter
) -> None:
    bot = Bot(http, router)
    await bot.press()
    async with asyncio.timeout(5):
        await bot.dispatcher.close()
    assert set(bot.store.values) == {KEY}  # the text was sent


# ---------------------------------------------------------------- the opener of max profanity


@pytest.mark.parametrize(
    ("answer", "text"),
    [
        pytest.param(explained(), SHOWN["en"], id="a text"),
        pytest.param(
            refusal(503, "llm_no_answer"),
            "No explanation: the AI model gave no text that can be shown. Explain asks again.",
            id="a refusal",
        ),
        pytest.param(httpx.Response(502), None, id="an API that is down"),
    ],
)
async def test_neither_the_text_nor_a_refusal_gets_an_opener(
    http: httpx.AsyncClient, router: respx.MockRouter, answer: httpx.Response, text: str | None
) -> None:
    router["explain"].mock(return_value=answer)
    bot = Bot(http, router, max_profanity=True)
    await bot.press()
    ((_, sent),) = bot.messages
    assert sent == text or (text is None and sent in PACKS["hardcore", "en"].texts[Key.API_DOWN])
