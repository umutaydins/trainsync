"""P9.9, ADR 0048: what a press of a proposal's button answers, against the fake Telegram API and a
stubbed trainsync API (both respx). Against the real one:
tests/integration/modules/chat/test_proposal_presses.py."""

# Turkish words below: the dotless i (U+0131) is a letter here, not a confusable.
# ruff: noqa: RUF001

import json
import random
from collections.abc import AsyncIterator, Iterator
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr
from structlog.testing import capture_logs

from tests.support.chat_links import ChatLinksApi, chat_links
from tests.support.telegram import BOT_TOKEN, BOT_URL, TELEGRAM, SleepRecorder, error, ok
from trainsync.core.settings import BotLang
from trainsync.entrypoints.bot.dispatcher import Commands, Dispatcher
from trainsync.integrations.telegram.client import TelegramApi, Update
from trainsync.modules.chat.proposal_messages import callback
from trainsync.modules.chat.proposals import ProposalFeature
from trainsync.modules.chat.read_api import ReadApi
from trainsync.modules.coach.categories import Category
from trainsync.modules.coach.lines import SAVAGE_MAX, MemoryRecentStore, load_pack
from trainsync.modules.coach.mode import CoachMode, MemorySoftModeStore
from trainsync.modules.coach.packs import PACKS, Key, Messages
from trainsync.modules.coach.voice import CoachVoice
from trainsync.modules.proposals.schemas import APPROVED_EXAMPLE, NUTRITION_EXAMPLE

NOW = datetime(2026, 12, 13, 18, 5, tzinfo=UTC)
API = "http://trainsync-api"
CHAT, USER, ID = 42, 7, 12
APPROVE, REJECT = f"pr:{ID}:a", f"pr:{ID}:r"

LOW_ADHERENCE = {
    "rule": "low_adherence",
    "atomic": True,
    "weeks": [{"week_start": "2026-12-07", "planned": 4, "done": 1}],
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


def proposal(status: str, **fields: Any) -> dict[str, Any]:
    """The program's proposal of the API's own example, as it answers it with this status."""
    return {**deepcopy(APPROVED_EXAMPLE), "id": ID, "status": status, **fields}


def targets(status: str, *, only: int | None = None) -> dict[str, Any]:
    """The proposal of targets of the API's example: 2250 kcal and 130 g, or one of the two."""
    body = {**deepcopy(NUTRITION_EXAMPLE), "id": ID, "status": status}
    if only is not None:
        body["changes"] = [{**body["changes"][only], "index": 0, "reason": 0}]
        body["reasons"] = [body["reasons"][only]]
    return body


def refusal(status: int, detail: Any) -> httpx.Response:
    return httpx.Response(status, json={"detail": detail})


class Bot:
    """One linked user, whose presses go through the dispatcher."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        router: respx.MockRouter,
        lang: BotLang = "en",
        *,
        max_profanity: bool = False,
    ) -> None:
        self.router = router
        self.msg = Messages(
            PACKS["hardcore" if max_profanity else "neutral", lang], random.Random(1)
        )
        voice = CoachVoice(
            msg=self.msg,
            mode=CoachMode(configured=max_profanity, soft=MemorySoftModeStore()),
            pack=load_pack(None, lang),
            recent=MemoryRecentStore(),
            rng=random.Random(2),
            profanity="max" if max_profanity else "roast",
        )
        api = ReadApi(http, API, SecretStr("bot-key"))
        self.dispatcher = Dispatcher(
            TelegramApi(http, SecretStr(BOT_TOKEN), base_url=TELEGRAM, sleep=SleepRecorder()),
            Commands(api, lambda: NOW, self.msg),
            chat_links(http, API, lambda: NOW),
            self.msg,
            features=[ProposalFeature(api, self.msg)],
            voice=voice,
        )

    async def press(self, data: str) -> None:
        await self.dispatcher.handle(
            Update.model_validate(
                {
                    "update_id": 1,
                    "callback_query": {
                        "id": "cq-1",
                        "data": data,
                        "message": {"message_id": 70, "chat": {"id": CHAT}},
                    },
                }
            )
        )

    def _bodies(self, name: str) -> list[dict[str, Any]]:
        return [json.loads(call.request.content) for call in self.router[name].calls]

    @property
    def toasts(self) -> list[str]:
        return [body.get("text", "") for body in self._bodies("answer")]

    @property
    def messages(self) -> list[str]:
        return [body["text"] for body in self._bodies("send")]

    @property
    def buttons_off(self) -> bool:
        bodies = self._bodies("edit")
        markup = {"inline_keyboard": []}
        assert bodies in (
            [],
            [{"chat_id": CHAT, "message_id": 70, "reply_markup": markup}],
        )
        return bool(bodies)


@pytest.fixture
def router() -> Iterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as mock:
        mock.post(f"{BOT_URL}/sendMessage", name="send").mock(return_value=ok({}))
        mock.post(f"{BOT_URL}/answerCallbackQuery", name="answer").mock(return_value=ok())
        mock.post(f"{BOT_URL}/editMessageReplyMarkup", name="edit").mock(return_value=ok())
        ChatLinksApi().link(CHAT, USER).install(mock, API)
        path = f"{API}/v1/proposals/{ID}"
        mock.post(f"{path}/approve", name="approve")
        mock.post(f"{path}/reject", name="reject")
        mock.get(path, name="get")
        yield mock


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


def outcomes(logs: list[Any]) -> list[dict[str, Any]]:
    return [entry for entry in logs if entry["event"] == "bot_proposal"]


def line(outcome: str) -> dict[str, Any]:
    ids = {"user_id": USER, "proposal_id": ID}
    return {"event": "bot_proposal", "log_level": "info", **ids, "outcome": outcome}


# ---------------------------------------------------------------- a decision that goes through


@pytest.mark.parametrize(
    ("lang", "data", "answer", "text"),
    [
        pytest.param(
            "en",
            APPROVE,
            proposal("approved"),
            "Approved. The changes are in your program.",
            id="a program, approved",
        ),
        pytest.param(
            "tr",
            APPROVE,
            proposal("approved"),
            "Onaylandı. Değişiklikler programında.",
            id="a program, approved, in Turkish",
        ),
        pytest.param(
            "en",
            REJECT,
            proposal("rejected"),
            "Rejected. Your program stays as it is.",
            id="a program, rejected",
        ),
        pytest.param(
            "tr",
            REJECT,
            proposal("rejected"),
            "Reddedildi. Programın olduğu gibi kalıyor.",
            id="a program, rejected, in Turkish",
        ),
        pytest.param(
            "en",
            APPROVE,
            targets("approved"),
            "Approved. New in your daily targets: 2250 kcal, 130 g of protein.",
            id="targets, approved",
        ),
        pytest.param(
            "tr",
            APPROVE,
            targets("approved"),
            "Onaylandı. Günlük hedeflerinde yeni olan: 2250 kcal, 130 g protein.",
            id="targets, approved, in Turkish",
        ),
        pytest.param(
            "en",
            APPROVE,
            targets("approved", only=0),
            "Approved. New in your daily targets: 2250 kcal.",
            id="the calories alone",
        ),
        pytest.param(
            "en",
            APPROVE,
            targets("approved", only=1),
            "Approved. New in your daily targets: 130 g of protein.",
            id="the protein alone",
        ),
        pytest.param(
            "en",
            REJECT,
            targets("rejected"),
            "Rejected. Your targets stay as they are.",
            id="targets, rejected",
        ),
        pytest.param(
            "tr",
            REJECT,
            targets("rejected"),
            "Reddedildi. Hedeflerin olduğu gibi kalıyor.",
            id="targets, rejected, in Turkish",
        ),
    ],
)
async def test_a_decision_is_confirmed_and_its_buttons_go(
    http: httpx.AsyncClient,
    router: respx.MockRouter,
    lang: BotLang,
    data: str,
    answer: dict[str, Any],
    text: str,
) -> None:
    pressed, other = ("approve", "reject") if data == APPROVE else ("reject", "approve")
    router[pressed].mock(return_value=httpx.Response(200, json=answer))
    bot = Bot(http, router, lang)
    with capture_logs() as logs:
        await bot.press(data)
    assert (bot.messages, bot.toasts, bot.buttons_off) == ([text], [""], True)
    assert outcomes(logs) == [line(answer["status"])]
    (call,) = router[pressed].calls
    assert call.request.headers["X-Acting-User"] == str(USER)
    # All of it and no note, whatever the API's defaults become.
    body = {"changes": None} if data == APPROVE else {"note": None}
    assert json.loads(call.request.content) == body
    assert (router[other].call_count, router["get"].call_count) == (0, 0)


# ---------------------------------------------------------------- what the API refuses

STALE = (
    "Not approved: what this proposal was worked out from has changed since, or it is more than a "
    "week old. A later weekly review can bring a new one.",
    "Onaylanmadı: bu önerinin dayandığı bilgiler o zamandan beri değişti ya da öneri bir haftadan "
    "eski. Sonraki bir haftalık değerlendirme yenisini getirebilir.",
)
NO_FIT = (
    "Not approved: these changes do not fit your program any more.",
    "Onaylanmadı: bu değişiklikler artık programına uymuyor.",
)
GONE = (
    "This proposal is not there any more, or it belongs to another account than the one linked to "
    "this chat.",
    "Bu öneri artık yok ya da bu sohbete bağlı hesaba ait değil.",
)
WAS_APPROVED = (
    "You have approved this proposal already. It stays approved.",
    "Bu öneriyi zaten onayladın. Onaylı kalıyor.",
)
WAS_REJECTED = (
    "You have rejected this proposal already. Nothing was changed.",
    "Bu öneriyi zaten reddettin. Hiçbir şey değişmedi.",
)
EXPIRED = (
    "This proposal has expired, and nothing was changed. A later weekly review can bring a new "
    "one.",
    "Bu önerinin süresi doldu ve hiçbir şey değişmedi. Sonraki bir haftalık değerlendirme yenisini "
    "getirebilir.",
)
decided = refusal(409, "proposal_decided")
gone = refusal(404, "proposal not found")


@pytest.mark.parametrize("lang", ["en", "tr"])
@pytest.mark.parametrize(
    ("data", "refused", "now", "texts", "toast", "outcome"),
    [
        pytest.param(
            APPROVE, decided, "approved", WAS_APPROVED, True, "decided", id="approved, again"
        ),
        pytest.param(
            REJECT, decided, "rejected", WAS_REJECTED, True, "decided", id="rejected, again"
        ),
        pytest.param(
            REJECT, decided, "approved", WAS_APPROVED, False, "decided", id="a no after a yes"
        ),
        pytest.param(
            APPROVE, decided, "rejected", WAS_REJECTED, False, "decided", id="a yes after a no"
        ),
        pytest.param(
            APPROVE, decided, "expired", EXPIRED, False, "decided", id="a yes once expired"
        ),
        pytest.param(REJECT, decided, "expired", EXPIRED, False, "decided", id="a no once expired"),
        pytest.param(
            APPROVE, decided, None, GONE, False, "gone", id="decided, and gone by the second call"
        ),
        pytest.param(APPROVE, gone, None, GONE, False, "gone", id="a yes to one that is gone"),
        pytest.param(REJECT, gone, None, GONE, False, "gone", id="a no to one that is gone"),
        pytest.param(
            APPROVE, refusal(409, "proposal_stale"), None, STALE, False, "stale", id="stale"
        ),
        pytest.param(
            APPROVE,
            refusal(422, "selection_not_applicable"),
            None,
            NO_FIT,
            False,
            "no_fit",
            id="not applicable",
        ),
        pytest.param(
            APPROVE,
            refusal(400, "unknown exercise ids: [999]"),
            None,
            NO_FIT,
            False,
            "no_fit",
            id="an exercise is gone",
        ),
    ],
)
async def test_every_refusal_says_what_is_true_and_takes_the_buttons_off(
    http: httpx.AsyncClient,
    router: respx.MockRouter,
    lang: BotLang,
    data: str,
    refused: httpx.Response,
    now: str | None,
    texts: tuple[str, str],
    toast: bool,
    outcome: str,
) -> None:
    router["approve" if data == APPROVE else "reject"].mock(return_value=refused)
    answer = gone if now is None else httpx.Response(200, json=proposal(now))
    router["get"].mock(return_value=answer)
    bot = Bot(http, router, lang)
    with capture_logs() as logs:
        await bot.press(data)
    text = texts[lang == "tr"]
    assert (bot.messages, bot.toasts) == (([], [text]) if toast else ([text], [""]))
    assert len(text) <= 200 or not toast
    assert bot.buttons_off
    assert outcomes(logs) == [line(outcome)]


@pytest.mark.parametrize("data", [APPROVE, REJECT])
@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(httpx.Response(503, text="<html>down</html>"), id="a gateway's page"),
        pytest.param(httpx.Response(500, json={"detail": "internal"}), id="an error of the API"),
        pytest.param(httpx.Response(500, json=["proposal_stale"]), id="no answer of the API"),
        pytest.param(refusal(401, "sign in or send a valid API key"), id="not let in"),
        pytest.param(httpx.ReadTimeout("no answer"), id="no answer in time"),
        pytest.param(httpx.ConnectError("no route"), id="not reached"),
    ],
)
async def test_an_api_that_is_down_keeps_the_buttons(
    http: httpx.AsyncClient,
    router: respx.MockRouter,
    data: str,
    answer: httpx.Response | Exception,
) -> None:
    """The press may have gone through, so another one is welcome: it decides, or hears so."""
    route = router["approve" if data == APPROVE else "reject"]
    if isinstance(answer, Exception):
        route.mock(side_effect=answer)
    else:
        route.mock(return_value=answer)
    bot = Bot(http, router)
    with capture_logs() as logs:
        await bot.press(data)
    down = bot.msg(Key.API_DOWN)
    assert (bot.messages, bot.toasts, bot.buttons_off) == ([down], [""], False)
    assert outcomes(logs) == []


async def test_an_api_that_goes_down_between_the_two_calls_keeps_the_buttons(
    http: httpx.AsyncClient, router: respx.MockRouter
) -> None:
    router["approve"].mock(return_value=decided)
    router["get"].mock(return_value=httpx.Response(502))
    bot = Bot(http, router)
    await bot.press(APPROVE)
    assert (bot.messages, bot.buttons_off) == ([bot.msg(Key.API_DOWN)], False)


# ---------------------------------------------------------------- Telegram refuses a part of it

TELEGRAM_ERRORS = [
    pytest.param(error(400, "Bad Request: query is too old"), id="refused"),
    pytest.param(error(429, "Too Many Requests", retry_after=3), id="too many"),
    pytest.param(httpx.Response(502, text="bad gateway"), id="down"),
    pytest.param(httpx.ReadTimeout("no answer"), id="no answer"),
]


def fails(route: respx.Route, answer: httpx.Response | Exception) -> None:
    if isinstance(answer, Exception):
        route.mock(side_effect=answer)
    else:
        route.mock(return_value=answer)


@pytest.mark.parametrize("answer", TELEGRAM_ERRORS)
async def test_a_toast_that_fails_keeps_neither_the_buttons_nor_the_answer(
    http: httpx.AsyncClient, router: respx.MockRouter, answer: httpx.Response | Exception
) -> None:
    router["approve"].mock(return_value=httpx.Response(200, json=proposal("approved")))
    fails(router["answer"], answer)
    bot = Bot(http, router)
    await bot.press(APPROVE)
    assert bot.messages == ["Approved. The changes are in your program."]
    assert bot.buttons_off


async def test_what_only_a_toast_would_have_said_comes_as_a_message_when_it_fails(
    http: httpx.AsyncClient, router: respx.MockRouter
) -> None:
    """A bot that stopped after the approval gets the press again, too late for a toast: the user
    has heard nothing yet, and the buttons go."""
    router["approve"].mock(return_value=decided)
    router["get"].mock(return_value=httpx.Response(200, json=proposal("approved")))
    fails(router["answer"], error(400, "Bad Request: query is too old"))
    bot = Bot(http, router, max_profanity=True)
    await bot.press(APPROVE)
    assert (bot.messages, bot.buttons_off) == ([WAS_APPROVED[0]], True)


async def test_a_toast_over_buttons_that_stay_is_no_message_when_it_fails(
    http: httpx.AsyncClient, router: respx.MockRouter
) -> None:
    fails(router["answer"], error(400, "Bad Request: query is too old"))
    bot = Bot(http, router)
    await bot.press("ci:20261213:0:rest")
    assert (router["answer"].call_count, bot.messages, bot.buttons_off) == (1, [], False)


@pytest.mark.parametrize("answer", TELEGRAM_ERRORS)
async def test_buttons_that_stay_do_not_keep_the_answer_away(
    http: httpx.AsyncClient, router: respx.MockRouter, answer: httpx.Response | Exception
) -> None:
    router["reject"].mock(return_value=httpx.Response(200, json=proposal("rejected")))
    fails(router["edit"], answer)
    bot = Bot(http, router)
    await bot.press(REJECT)
    assert (bot.messages, bot.toasts) == (["Rejected. Your program stays as it is."], [""])


# ---------------------------------------------------------------- what is no button of ours


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(callback(ID, "e"), id="the explanation, not built yet"),
        pytest.param(f"pr:{ID}:x", id="another action"),
        pytest.param(f"pr:{ID}:ar", id="two actions"),
        pytest.param(f"pr:{'1' * 19}:a", id="an id no column holds"),
        pytest.param("pr:-12:a", id="a negative id"),
        pytest.param("pr:１２:a", id="digits of another script"),
        pytest.param(f"pr:{ID}:a\n", id="a line end"),
        pytest.param(f"x{APPROVE}", id="another prefix"),
    ],
)
async def test_other_data_is_not_read_as_a_decision(
    http: httpx.AsyncClient, router: respx.MockRouter, data: str
) -> None:
    bot = Bot(http, router)
    with capture_logs() as logs:
        await bot.press(data)
    assert [router[name].call_count for name in ("approve", "reject", "get")] == [0, 0, 0]
    assert (bot.messages, bot.toasts, bot.buttons_off) == (
        [],
        [bot.msg(Key.CHECKIN_STALE)],
        False,
    )
    assert outcomes(logs) == []


async def test_the_longest_id_is_read(http: httpx.AsyncClient, router: respx.MockRouter) -> None:
    longest = "9" * 18
    route = router.post(f"{API}/v1/proposals/{longest}/approve").mock(return_value=gone)
    await Bot(http, router).press(f"pr:{longest}:a")
    assert route.call_count == 1


# ---------------------------------------------------------------- the opener of max profanity


@pytest.mark.parametrize(
    ("data", "answer", "opener"),
    [
        pytest.param(APPROVE, proposal("approved"), True, id="a program, approved"),
        pytest.param(REJECT, proposal("rejected"), True, id="a program, rejected"),
        pytest.param(
            APPROVE, proposal("approved", reasons=[LOW_ADHERENCE]), False, id="few days, approved"
        ),
        pytest.param(
            REJECT, proposal("rejected", reasons=[LOW_ADHERENCE]), False, id="few days, rejected"
        ),
        pytest.param(
            APPROVE, proposal("approved", reasons=[VOLUME_CUT]), False, id="a volume cut, approved"
        ),
        pytest.param(
            REJECT, proposal("rejected", reasons=[VOLUME_CUT]), False, id="a volume cut, rejected"
        ),
        pytest.param(APPROVE, targets("approved"), False, id="targets, approved"),
        pytest.param(REJECT, targets("rejected"), False, id="targets, rejected"),
        pytest.param(APPROVE, refusal(409, "proposal_stale"), False, id="stale"),
        pytest.param(APPROVE, refusal(422, "selection_not_applicable"), False, id="no fit"),
        pytest.param(REJECT, gone, False, id="gone"),
        pytest.param(REJECT, decided, False, id="decided the other way"),
        pytest.param(APPROVE, httpx.Response(503), False, id="the API is down"),
    ],
)
async def test_only_a_decision_on_a_program_that_is_not_calm_gets_an_opener(
    http: httpx.AsyncClient,
    router: respx.MockRouter,
    data: str,
    answer: dict[str, Any] | httpx.Response,
    opener: bool,
) -> None:
    if isinstance(answer, dict):
        answer = httpx.Response(200, json=answer)
    router["approve" if data == APPROVE else "reject"].mock(return_value=answer)
    router["get"].mock(return_value=httpx.Response(200, json=proposal("approved")))
    bot = Bot(http, router, max_profanity=True)
    await bot.press(data)
    (text,) = bot.messages
    assert (text.split("\n", 1)[0] in SAVAGE_MAX["en"][Category.MAX_OPENER]) is opener, text
    if opener:
        assert text.split("\n", 1)[1] in (
            "Approved. It's in the program.",
            "Rejected. The program stays as it is.",
        )


async def test_no_opener_when_the_api_cannot_say_whose_chat_it_is(
    http: httpx.AsyncClient, router: respx.MockRouter
) -> None:
    links = ChatLinksApi()
    links.down = True
    links.install(router, API)
    bot = Bot(http, router, max_profanity=True)
    await bot.press(APPROVE)
    (text,) = bot.messages
    assert text in PACKS["hardcore", "en"].texts[Key.API_DOWN]
    assert bot.toasts == [""]
