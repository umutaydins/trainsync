"""P9.15 spec item 6, A14: `notify_hevy_workout` sends the `/done` summary of a new Hevy workout to
its user's linked chat, once, in the user's language and tone. The claim `(hevy_workout,
workouts.id)` comes before the send: a second run is a duplicate; a definite failure releases it
and arq tries again with backoff; an unknown outcome keeps it. No chat: disabled; a gone or an
app workout: skipped. No line holds the workout's title or note. Telegram is respx; the workouts
are applied as the Hevy import applies them, for two users with other contents (ADR 0035)."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import respx
import structlog
from arq import Retry
from arq.worker import Function
from prometheus_client import REGISTRY
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_hevy.seed import FakeExercise, FakeSet, FakeWorkout, template
from tests.support.accounts import Account, create_user
from tests.support.hevy_connections import connect_hevy
from tests.support.hevy_links import builtin_id, link_template
from tests.support.linked import link_chat
from tests.support.telegram import (
    BOT_TOKEN,
    BOT_URL,
    TELEGRAM,
    SleepRecorder,
    error,
    ok,
    sent_messages,
)
from trainsync.core.clock import utc_now
from trainsync.core.crypto import TokenCipher
from trainsync.core.settings import Settings
from trainsync.entrypoints.worker.settings import WorkerSettings
from trainsync.integrations.hevy.models import Workout as HevyWorkout
from trainsync.integrations.telegram.client import TelegramApi
from trainsync.integrations.telegram.notifier import TelegramNotifier
from trainsync.modules.coach.packs import messages_for
from trainsync.modules.hevy.apply import apply_updated
from trainsync.modules.hevy.models import LinkOrigin
from trainsync.modules.notifications.hevy_summary import notify_hevy_workout, send_hevy_summary
from trainsync.modules.notifications.models import Notification
from trainsync.modules.notifications.tasks import NOTIFY_CTX_KEY, NOTIFY_MAX_TRIES, NotifyDeps
from trainsync.modules.training.models import Workout
from trainsync.modules.training.workout_detail import progression_rules

BENCH = template("79D0BB3A")  # in the committed map: the built-in bench press
NOW = datetime(2026, 10, 16, 18, 5, tzinfo=UTC)
ALICE_CHAT, BOB_CHAT = 1001, 2002
TITLE, NOTE = "Canary title Q7", "Canary note Z9"


def _fake(
    workout_id: str, day: int, sets: list[tuple[float, int]], *, title: str = "Push"
) -> FakeWorkout:
    """Bench only, from 17:00 to 18:00 on that day of October 2026, saved a minute later."""
    start = datetime(2026, 10, day, 17, 0, tzinfo=UTC)
    saved = start + timedelta(hours=1, minutes=1)
    return FakeWorkout(
        id=workout_id,
        title=title,
        start_time=start,
        end_time=start + timedelta(hours=1),
        created_at=saved,
        updated_at=saved,
        exercises=[
            FakeExercise(0, BENCH, [FakeSet(i, "normal", w, r) for i, (w, r) in enumerate(sets)])
        ],
        description=NOTE if title == TITLE else None,
    )


async def _hevy_user(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, email: str, n: int
) -> Account:
    user = await create_user(sessionmaker, email)
    await connect_hevy(
        sessionmaker, cipher, user.id, hevy_user_id=f"hevy-user-{n}", key=f"fake-hevy-key-{n}"
    )
    bench = await builtin_id(sessionmaker, "bench-press")
    await link_template(
        sessionmaker, user.id, BENCH.id, origin=LinkOrigin.BUILTIN, exercise_id=bench
    )
    return user


async def _applied(
    sessionmaker: async_sessionmaker[AsyncSession], user: Account, fake: FakeWorkout
) -> int:
    applied = await apply_updated(
        sessionmaker, user.id, HevyWorkout.model_validate(fake.to_json()), NOW
    )
    assert applied.inserted is not None
    return applied.inserted.workout_id


@pytest.fixture
def cipher(integration_settings: Settings) -> TokenCipher:
    return TokenCipher.from_settings(integration_settings)


@pytest.fixture
async def alice(sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher) -> Account:
    return await _hevy_user(sessionmaker, cipher, "alice@example.com", 1)


@pytest.fixture
async def bob(sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher) -> Account:
    return await _hevy_user(sessionmaker, cipher, "bob@example.com", 2)


@pytest.fixture
async def workouts(
    sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> tuple[int, int]:
    """(alice's new workout, bob's): alice benched 60 x 8 before, bob 100 x 5 (one built-in
    exercise for both); now alice 80 x 5 twice, bob 90 x 3."""
    await _applied(
        sessionmaker, alice, _fake("0d3c2b1a-0000-4000-8000-0000000000a0", 10, [(60, 8)])
    )
    await _applied(sessionmaker, bob, _fake("0d3c2b1a-0000-4000-8000-0000000000b0", 9, [(100, 5)]))
    mine = await _applied(
        sessionmaker,
        alice,
        _fake("0d3c2b1a-0000-4000-8000-0000000000a1", 16, [(80, 5), (80, 5)], title=TITLE),
    )
    theirs = await _applied(
        sessionmaker, bob, _fake("0d3c2b1a-0000-4000-8000-0000000000b1", 16, [(90, 3)])
    )
    return mine, theirs


@pytest.fixture
async def telegram_http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


@pytest.fixture
def telegram() -> AsyncIterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as router:
        yield router


@pytest.fixture
def send(telegram: respx.MockRouter) -> respx.Route:
    return telegram.post(f"{BOT_URL}/sendMessage", name="send").mock(return_value=ok({}))


@pytest.fixture
def deps(
    sessionmaker: async_sessionmaker[AsyncSession],
    telegram_http: httpx.AsyncClient,
    integration_settings: Settings,
) -> NotifyDeps:
    api = TelegramApi(
        telegram_http,
        SecretStr(BOT_TOKEN),
        base_url=TELEGRAM,
        sleep=SleepRecorder(),
        max_attempts=2,
    )
    settings = integration_settings
    return NotifyDeps(
        sessionmaker,
        TelegramNotifier(api),
        settings,
        utc_now,
        messages_for(settings),
        progression_rules(settings),
    )


async def _run_like_arq(deps: NotifyDeps, workout_id: int) -> tuple[str, list[Retry]]:
    """The job as arq runs it: again after every `Retry`, `job_try` counting up."""
    retries: list[Retry] = []
    for job_try in range(1, NOTIFY_MAX_TRIES + 1):
        ctx: dict[str, Any] = {NOTIFY_CTX_KEY: deps, "job_try": job_try}
        try:
            return await notify_hevy_workout(ctx, workout_id), retries
        except Retry as retry:
            retries.append(retry)
    return "max_tries", retries


async def _claims(sessionmaker: async_sessionmaker[AsyncSession]) -> list[tuple[int, str, int]]:
    async with sessionmaker() as session:
        rows = await session.execute(
            select(Notification.user_id, Notification.kind, Notification.object_id).order_by(
                Notification.id
            )
        )
    return [tuple(row) for row in rows.tuples()]  # type: ignore[misc]


def _counted(outcome: str) -> float:
    labels = {"channel": "telegram", "outcome": outcome}
    return REGISTRY.get_sample_value("notifications_total", labels) or 0.0


async def test_each_user_s_summary_goes_to_their_chat_in_their_language_and_tone(
    deps: NotifyDeps,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    workouts: tuple[int, int],
    send: respx.Route,
) -> None:
    """The `/done` numbers of the user's own workout (sets, exercises, volume, duration) and the
    records against the user's own history: bob's heavier bench is no record of alice's."""
    await link_chat(sessionmaker, ALICE_CHAT, alice.id, lang="tr", tone="hardcore")
    await link_chat(sessionmaker, BOB_CHAT, bob.id, lang="en", tone="neutral")
    mine, theirs = workouts

    assert await send_hevy_summary(deps, mine) == "sent"
    assert await send_hevy_summary(deps, theirs) == "sent"

    assert [(m["chat_id"], m["text"].splitlines()) for m in sent_messages(send)] == [
        (
            ALICE_CHAT,
            [
                "Hevy'den antrenman",
                "Bitti: 2 set · 1 egzersiz · 800 kg · 1h 00m. Helal.",
                "Yeni rekorlar. Hassiktir, işte bu:",
                "🏆 Bench Press: 80 kg x 5",
                "🏆 Bench Press: e1RM 93.33 kg",
                "🏆 Bench Press: seans hacmi 800 kg",
            ],
        ),
        (
            BOB_CHAT,
            [
                "Workout from Hevy",
                "Workout done: 1 sets · 1 exercises · 270 kg · 1h 00m",
                "New records:",
                "🏆 Bench Press: 90 kg x 3",  # his first 3-rep set
            ],
        ),
    ]
    assert await _claims(sessionmaker) == [
        (alice.id, "hevy_workout", mine),
        (bob.id, "hevy_workout", theirs),
    ]


async def test_the_job_twice_sends_one_message(
    deps: NotifyDeps,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    workouts: tuple[int, int],
    send: respx.Route,
) -> None:
    """A second run (a second enqueue after arq dropped the first one's result, or the webhook
    and the sync meeting): the claim makes it a duplicate."""
    await link_chat(sessionmaker, ALICE_CHAT, alice.id)
    mine, _ = workouts
    duplicates = _counted("hevy_duplicate")

    assert await notify_hevy_workout({NOTIFY_CTX_KEY: deps}, mine) == "sent"
    assert await notify_hevy_workout({NOTIFY_CTX_KEY: deps}, mine) == "duplicate"

    assert len(sent_messages(send)) == 1
    assert await _claims(sessionmaker) == [(alice.id, "hevy_workout", mine)]
    assert _counted("hevy_duplicate") == duplicates + 1


async def test_a_definite_failure_releases_the_claim_and_retries_with_backoff(
    deps: NotifyDeps,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    workouts: tuple[int, int],
    telegram: respx.MockRouter,
) -> None:
    await link_chat(sessionmaker, ALICE_CHAT, alice.id)
    mine, _ = workouts
    route = telegram.post(f"{BOT_URL}/sendMessage").mock(
        side_effect=[error(400, "chat not found")] * 2 + [ok({})]
    )

    outcome, retries = await _run_like_arq(deps, mine)

    assert outcome == "sent"
    assert [r.defer_score for r in retries] == [10_000, 30_000]
    assert route.call_count == 3
    assert await _claims(sessionmaker) == [(alice.id, "hevy_workout", mine)]


async def test_an_unknown_outcome_keeps_the_claim(
    deps: NotifyDeps,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    workouts: tuple[int, int],
    telegram: respx.MockRouter,
) -> None:
    await link_chat(sessionmaker, ALICE_CHAT, alice.id)
    mine, _ = workouts
    route = telegram.post(f"{BOT_URL}/sendMessage").mock(side_effect=httpx.ReadTimeout("slow"))

    assert await send_hevy_summary(deps, mine) == "unknown"
    assert await send_hevy_summary(deps, mine) == "duplicate"

    assert route.call_count == 1  # never risk a second message
    assert await _claims(sessionmaker) == [(alice.id, "hevy_workout", mine)]


async def test_no_chat_is_disabled_and_a_gone_or_an_app_workout_is_skipped(
    deps: NotifyDeps,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    workouts: tuple[int, int],
    send: respx.Route,
) -> None:
    """Bob linked no chat: his summary goes nowhere, alice's chat included."""
    await link_chat(sessionmaker, ALICE_CHAT, alice.id)
    _, theirs = workouts
    async with sessionmaker.begin() as session:
        app_workout = Workout(
            user_id=alice.id, client_id=uuid.uuid4(), started_at=NOW, ended_at=NOW
        )
        session.add(app_workout)
        await session.flush()
        app_id = app_workout.id
    disabled, skipped = _counted("hevy_disabled"), _counted("hevy_skipped")

    assert await send_hevy_summary(deps, theirs) == "disabled"
    assert await send_hevy_summary(deps, app_id) == "skipped"
    assert await send_hevy_summary(deps, 987_654) == "skipped"

    assert send.call_count == 0
    assert await _claims(sessionmaker) == []
    assert (_counted("hevy_disabled"), _counted("hevy_skipped")) == (disabled + 1, skipped + 2)


async def test_no_line_holds_the_title_or_the_note(
    deps: NotifyDeps,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    workouts: tuple[int, int],
    telegram: respx.MockRouter,
) -> None:
    """Every line of a failure, a retry, a send and an unknown outcome: ids and fixed words."""
    await link_chat(sessionmaker, ALICE_CHAT, alice.id)
    mine, _ = workouts
    telegram.post(f"{BOT_URL}/sendMessage").mock(
        side_effect=[error(400, "chat not found"), ok({}), httpx.ReadTimeout("slow")]
    )

    with structlog.testing.capture_logs() as entries:
        assert (await _run_like_arq(deps, mine))[0] == "sent"
        async with sessionmaker.begin() as session:
            await session.execute(delete(Notification))
        assert await send_hevy_summary(deps, mine) == "unknown"

    for entry in entries:
        assert "Canary" not in repr(entry), entry  # the title's and the note's common word
    (sent,) = [e for e in entries if e["event"] == "notification_sent"]
    assert sent == {
        "event": "notification_sent",
        "log_level": "info",
        "workout_id": mine,
        "kind": "hevy_workout",
        "channel": "telegram",
    }
    (retry,) = [e for e in entries if e["event"] == "notification_retry"]
    assert (retry["log_level"], retry["job_try"]) == ("warning", 1)
    (unknown,) = [e for e in entries if e["event"] == "notification_delivery_unknown"]
    assert (unknown["log_level"], unknown["workout_id"], unknown["kind"]) == (
        "warning",
        mine,
        "hevy_workout",
    )


def test_the_worker_runs_the_job_with_the_tries_of_the_new_activity_message() -> None:
    """Registered by name, five tries (a definite failure is a `Retry`), the worker's kept result
    (an hour): a second enqueue within it is refused by the job id."""
    jobs = {f.name: f for f in WorkerSettings.functions if isinstance(f, Function)}
    job = jobs["notify_hevy_workout"]
    assert (job.max_tries, job.keep_result_s) == (NOTIFY_MAX_TRIES, None)
    assert jobs["notify_new_activity"].max_tries == NOTIFY_MAX_TRIES
