"""P9.14 spec item 4: the first import, `hevy_backfill`, against fake_hevy (ADR 0040, "Sync by
events"). Acceptance: after the first import the number of `hevy_workouts` rows equals the fake's
`GET /v1/workouts/count`, and importing again changes no row; two users with keys each import only
their own rows."""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
import structlog
from arq import Retry
from arq.worker import Worker
from fastapi import FastAPI
from prometheus_client import REGISTRY
from pydantic import SecretStr
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_hevy.seed import FakeExercise, FakeSet, FakeTemplate, FakeWorkout, make_workout, template
from fake_hevy.state import FakeHevyState
from fake_strava.clock import FakeClock
from tests.conftest import FAKE_HEVY_BASE_URL
from tests.support.accounts import Account, create_user, signed_in
from tests.support.fake_server import run_fake_hevy
from tests.support.hevy import NOW, ManualClock, Recorder, fake_backed_client
from tests.support.hevy_connections import (
    KEY_1,
    KEY_2,
    connect_hevy,
    connection_of,
    hevy_requests,
    queued,
)
from tests.support.hevy_links import job_ctx
from tests.support.hevy_workouts import hevy_workout_json, rows_of
from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import redis_settings
from trainsync.core.settings import Settings
from trainsync.entrypoints.worker.settings import WorkerSettings
from trainsync.integrations.hevy.budget import Allowance, Priority
from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.errors import HevyCircuitOpen, HevyRateLimited, HevyUnavailable
from trainsync.integrations.hevy.models import WorkoutEventsPage
from trainsync.modules.hevy.access import HevyAccess
from trainsync.modules.hevy.models import HevyConnection, HevyStatus
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.hevy.tasks import (
    HevyDeps,
    hevy_backfill,
    hevy_deps,
    hevy_reproject,
    hevy_sync_templates,
)
from trainsync.modules.notifications.models import Notification
from trainsync.modules.stats.models import UserDataVersion

EVENTS = "/v1/workouts/events"
# fake_hevy seeds 40 workouts and one deleted workout per account: 41 events, 10 a page.
PAGES = 5
NOT_PROJECTED = {"duration", "weight_duration", "distance_duration", "short_distance_weight"}


@dataclass
class _Priorities(Recorder):
    """A permissive budget that records the priority of every call."""

    seen: list[Priority] = field(default_factory=list)

    async def allow(self, priority: Priority) -> Allowance:
        self.seen.append(priority)
        return Allowance(True)


# A workout that ended five minutes before the import ran (P9.15).
RECENT = "0d3c2b1a-0000-4000-8000-0000000000f1"


@pytest.fixture
def sent() -> list[httpx.Request]:
    return []


@pytest.fixture
def priorities() -> _Priorities:
    return _Priorities()


@pytest.fixture
async def hevy_client(
    fake_hevy_app: FastAPI,
    hevy_settings: Settings,
    sent: list[httpx.Request],
    priorities: _Priorities,
) -> AsyncIterator[HevyClient]:
    """The fake-backed client, recording every request it sends and the priority it asks for."""

    async def record(request: httpx.Request) -> None:
        sent.append(request)

    transport = httpx.ASGITransport(app=fake_hevy_app)
    async with httpx.AsyncClient(
        transport=transport, base_url=FAKE_HEVY_BASE_URL, event_hooks={"request": [record]}
    ) as http:
        yield fake_backed_client(http, hevy_settings, budget=priorities)


def _event_pages(sent: list[httpx.Request]) -> list[int]:
    return [int(r.url.params["page"]) for r in sent if r.url.path == EVENTS]


def _ctx(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    user: Account,
    **kwargs: Any,
) -> dict[str, Any]:
    return job_ctx(sessionmaker, cipher, hevy_client, f"hevy-backfill:{user.id}", **kwargs)


async def _connect(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    user: Account,
    number: int,
    status: HevyStatus = HevyStatus.ACTIVE,
) -> None:
    await connect_hevy(
        sessionmaker,
        cipher,
        user.id,
        hevy_user_id=fake_hevy.account_number(number).id,
        key=KEY_1 if number == 1 else KEY_2,
        status=status,
    )


async def _connected(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    user: Account,
    number: int,
) -> None:
    """The user connected to fake_hevy's `number`-th account, with the links of a template
    sync."""
    await _connect(sessionmaker, cipher, fake_hevy, user, number)
    ctx = job_ctx(sessionmaker, cipher, hevy_client, f"hevy-templates:{user.id}")
    assert await hevy_sync_templates(ctx, user.id) == "synced"


async def _version(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> int:
    async with sessionmaker() as session:
        found = await session.scalar(
            select(UserDataVersion.version).where(UserDataVersion.user_id == user_id)
        )
    return int(found or 0)


async def _set_import_state(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, **values: object
) -> None:
    async with sessionmaker.begin() as session:
        await session.execute(
            update(HevyConnection).where(HevyConnection.user_id == user_id).values(**values)
        )


async def _cursor(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int
) -> dict[str, Any] | None:
    connection = await connection_of(sessionmaker, user_id)
    assert connection is not None
    return connection.backfill_cursor


class _Ticking:
    """A clock that moves a second at every call."""

    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


# ---------------------------------------------------------------- the import


async def test_the_first_import_matches_the_fake_s_count(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await _connected(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1)
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, clock=_Ticking())
    assert await hevy_backfill(ctx, alice.id) == "finished"

    count = await hevy_client.workout_count(SecretStr(KEY_1))
    account = fake_hevy.account_number(1)
    rows = await rows_of(sessionmaker, alice.id)
    assert len(rows["hevy_workouts"]) == count == len(account.workouts) == 40
    # Every workout once, the deleted one of the seed not at all.
    assert {r["hevy_workout_id"] for r in rows["hevy_workouts"]} == set(account.workouts)
    assert [r["source"] for r in rows["workouts"]] == ["hevy"] * count
    projected = sum(int(r["projected_sets"]) for r in rows["hevy_workouts"])
    assert projected == len(rows["workout_sets"]) > 0
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert connection.backfill_cursor == {"page": PAGES, "page_count": PAGES}
    assert connection.backfill_started_at is not None
    assert connection.backfill_finished_at is not None
    # The incremental sync reads from the import's start; the import ended later.
    assert connection.events_since == connection.backfill_started_at
    assert connection.last_synced_at == connection.backfill_finished_at
    assert connection.backfill_started_at < connection.backfill_finished_at


async def test_importing_again_changes_no_row(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await _connected(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1)
    clock = ManualClock()
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, clock=clock)
    assert await hevy_backfill(ctx, alice.id) == "finished"
    before = await rows_of(sessionmaker, alice.id)
    version = await _version(sessionmaker, alice.id)

    # The import from the start again, a day later.
    await _set_import_state(
        sessionmaker,
        alice.id,
        backfill_started_at=None,
        backfill_cursor=None,
        backfill_finished_at=None,
        events_since=None,
    )
    clock.advance(timedelta(days=1))
    assert await hevy_backfill(ctx, alice.id) == "finished"

    assert await rows_of(sessionmaker, alice.id) == before
    assert await _version(sessionmaker, alice.id) == version


async def test_the_import_yields_after_its_page_cap(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
    sent: list[httpx.Request],
) -> None:
    await _connected(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1)
    clock = ManualClock()
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, backfill_pages=2, clock=clock)
    for page in (2, 4):
        with pytest.raises(Retry) as yielded:
            await hevy_backfill(ctx, alice.id)
        assert yielded.value.defer_score == 1000  # a second, behind the jobs queued meanwhile
        assert await _cursor(sessionmaker, alice.id) == {"page": page, "page_count": PAGES}
        clock.advance(timedelta(minutes=1))
    assert await hevy_backfill(ctx, alice.id) == "finished"

    # Each run goes on after the stored page.
    assert _event_pages(sent) == [1, 2, 3, 4, 5]
    assert len((await rows_of(sessionmaker, alice.id))["hevy_workouts"]) == 40
    # The import started with its first run: the incremental sync reads from there.
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert (connection.backfill_started_at, connection.events_since) == (NOW, NOW)
    assert connection.backfill_finished_at == NOW + timedelta(minutes=2)


async def test_the_import_reads_since_the_epoch_at_low_priority(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
    sent: list[httpx.Request],
    priorities: _Priorities,
) -> None:
    """docs/research/hevy-builtin-template-ids.md, implication 6: `since` on every call, the epoch
    included. Low priority: the import leaves the last fifth of the shared budget to the
    incremental syncs (ADR 0040, "Budget")."""
    await _connected(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1)
    priorities.seen.clear()
    assert await hevy_backfill(_ctx(sessionmaker, cipher, hevy_client, alice), alice.id) == (
        "finished"
    )
    events = [r for r in sent if r.url.path == EVENTS]
    assert [dict(r.url.params) for r in events] == [
        {"page": str(page), "pageSize": "10", "since": "1970-01-01T00:00:00Z"}
        for page in range(1, PAGES + 1)
    ]
    assert priorities.seen == ["low"] * PAGES


class _Answering(HevyAccess):
    """Answers every call with this events page, as the client parses it."""

    def __init__(self, page: dict[str, object]) -> None:
        self.page = WorkoutEventsPage.model_validate(page)

    async def call[T](
        self, user_id: int, request: Callable[[HevyClient, SecretStr], Awaitable[T]]
    ) -> T:
        return self.page  # type: ignore[return-value]


async def test_the_events_of_a_page_are_applied_oldest_first(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """A16: Hevy gives a page newest first, and fake_hevy never puts two events of one workout
    in its feed. A workout edited and then deleted at Hevy ends deleted."""
    await _connected(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1)
    workout_id = "0d3c2b1a-0000-4000-8000-0000000000e1"
    page = {
        "page": 1,
        "page_count": 1,
        "events": [
            {"type": "deleted", "id": workout_id, "deleted_at": "2026-11-03T08:00:00Z"},
            {
                "type": "updated",
                "workout": hevy_workout_json(workout_id, updated_at="2026-11-02T18:01:00Z"),
            },
        ],
    }
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, access=_Answering(page))
    with structlog.testing.capture_logs() as entries:
        assert await hevy_backfill(ctx, alice.id) == "finished"
    assert await rows_of(sessionmaker, alice.id) == {
        "workouts": [],
        "workout_sets": [],
        "hevy_workouts": [],
    }
    (line,) = [e for e in entries if e["event"] == "hevy_backfill_finished"]
    assert (line["updated"], line["deleted"]) == (1, 1)


class _AheadMeanwhile(HevyAccess):
    """Calls Hevy; meanwhile another run of the import stored a later page."""

    def __init__(self, inner: HevyAccess, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self.inner = inner
        self.sessionmaker = sessionmaker

    async def call[T](
        self, user_id: int, request: Callable[[HevyClient, SecretStr], Awaitable[T]]
    ) -> T:
        answer = await self.inner.call(user_id, request)
        await _set_import_state(
            self.sessionmaker, user_id, backfill_cursor={"page": 4, "page_count": PAGES}
        )
        return answer


async def test_the_cursor_never_moves_back(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await _connected(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1)
    await _set_import_state(
        sessionmaker,
        alice.id,
        backfill_started_at=NOW,
        backfill_cursor={"page": 1, "page_count": PAGES},
    )
    inner = HevyAccess(sessionmaker, cipher, hevy_client, enabled=True)
    access = _AheadMeanwhile(inner, sessionmaker)
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, access=access, backfill_pages=1)
    with pytest.raises(Retry):
        await hevy_backfill(ctx, alice.id)  # page 2 applied
    assert await _cursor(sessionmaker, alice.id) == {"page": 4, "page_count": PAGES}


# ---------------------------------------------------------------- pauses and deferrals


class _Failing(HevyAccess):
    """Every call fails with `error`, as the client raises it."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    async def call[T](
        self, user_id: int, request: Callable[[HevyClient, SecretStr], Awaitable[T]]
    ) -> T:
        raise self.error


class _DisconnectedMeanwhile(HevyAccess):
    """Calls Hevy, then the user disconnects before the job writes."""

    def __init__(self, inner: HevyAccess, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self.inner = inner
        self.sessionmaker = sessionmaker

    async def call[T](
        self, user_id: int, request: Callable[[HevyClient, SecretStr], Awaitable[T]]
    ) -> T:
        answer = await self.inner.call(user_id, request)
        async with self.sessionmaker.begin() as session:
            await HevyConnectionRepository(session, user_id).start_disconnect()
        return answer


@pytest.mark.parametrize(
    ("case", "outcome"),
    [("hevy off", "paused"), ("key refused", "paused"), ("disconnected meanwhile", "skipped")],
    ids=["hevy off", "key refused", "disconnected meanwhile"],
)
async def test_paused_and_skipped(
    case: str,
    outcome: str,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    """Nothing is written; while Hevy is off or the key is refused no request is made."""
    status = HevyStatus.INVALID if case == "key refused" else HevyStatus.ACTIVE
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1, status=status)
    kwargs: dict[str, Any] = {"enabled": case != "hevy off"}
    if case == "disconnected meanwhile":
        inner = HevyAccess(sessionmaker, cipher, hevy_client, enabled=True)
        kwargs["access"] = _DisconnectedMeanwhile(inner, sessionmaker)
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, **kwargs)
    with structlog.testing.capture_logs() as entries:
        assert await hevy_backfill(ctx, alice.id) == outcome

    if outcome == "paused":
        assert await hevy_requests(fake_hevy_client) == 0
    assert await rows_of(sessionmaker, alice.id) == {
        "workouts": [],
        "workout_sets": [],
        "hevy_workouts": [],
    }
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert (connection.backfill_cursor, connection.backfill_finished_at) == (None, None)
    (line,) = [e for e in entries if e["event"] == "hevy_workouts_paused"]
    assert (line["log_level"], line["user_id"], line["kind"]) == ("info", alice.id, "backfill")


@pytest.mark.parametrize(
    ("error", "defer"),
    [
        (HevyRateLimited(NOW + timedelta(seconds=90)), timedelta(seconds=91)),
        (HevyCircuitOpen(NOW + timedelta(seconds=30)), timedelta(seconds=31)),
        (HevyUnavailable("timeout"), timedelta(seconds=60)),
    ],
    ids=["rate limited", "breaker open", "hevy down"],
)
async def test_rate_limit_breaker_and_outage_defer_the_import(
    error: Exception,
    defer: timedelta,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, access=_Failing(error))
    with structlog.testing.capture_logs() as entries, pytest.raises(Retry) as deferred:
        await hevy_backfill(ctx, alice.id)
    assert deferred.value.defer_score == defer.total_seconds() * 1000
    assert (await rows_of(sessionmaker, alice.id))["hevy_workouts"] == []
    (line,) = [e for e in entries if e["event"] == "hevy_workouts_deferred"]
    assert {k: v for k, v in line.items() if k != "event"} == {
        "log_level": "info",
        "user_id": alice.id,
        "kind": "backfill",
        "error": type(error).__name__,
        "resume_at": (NOW + defer).isoformat(),
    }


# ---------------------------------------------------------------- links, messages, users


class _Queue:
    """Records the template syncs and re-projections queued; any other job fails the test."""

    def __init__(self) -> None:
        self.templates: list[tuple[int, timedelta | None]] = []
        self.reprojections: list[tuple[int, str | None]] = []

    async def enqueue_hevy_sync_templates(
        self, user_id: int, *, defer: timedelta | None = None
    ) -> bool:
        self.templates.append((user_id, defer))
        return True

    async def enqueue_hevy_reproject(
        self, user_id: int, template_id: str | None, changed_at: datetime
    ) -> bool:
        self.reprojections.append((user_id, template_id))
        return True


async def test_sets_without_a_link_are_repaired(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """R10, A19: the import usually reads its pages before the template sync at connect wrote
    the links. Each page with a set without a link queues the template sync; once the links are
    there, the template sync queues one re-projection, which stores the sets. A template in no
    list keeps its sets unstored and queues nothing more."""
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    account = fake_hevy.account_number(1)
    gone = FakeTemplate("T-GONE", "Gone", "weight_reps", "chest", (), "barbell")
    workout = make_workout(
        "0d3c2b1a-0000-4000-8000-0000000000a1",
        NOW - timedelta(days=400),
        [FakeExercise(0, gone, [FakeSet(0, "normal", 60.0, 8)])],
        "Push Day",
    )
    account.workouts[workout.id] = workout
    queue = _Queue()
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, queue=queue)
    assert await hevy_backfill(ctx, alice.id) == "finished"
    # Every page had a set without a link; each queues the template sync 15 minutes late, under
    # its one job id, so the real queue keeps one (A15, P9.14 QA finding 4).
    assert queue.templates == [(alice.id, timedelta(minutes=15))] * PAGES
    rows = await rows_of(sessionmaker, alice.id)
    assert rows["workout_sets"] == []
    assert all(r["skipped"].get("no_link", 0) > 0 for r in rows["hevy_workouts"])

    templates_ctx = job_ctx(
        sessionmaker, cipher, hevy_client, f"hevy-templates:{alice.id}", queue=queue
    )
    assert await hevy_sync_templates(templates_ctx, alice.id) == "synced"
    assert queue.reprojections == [(alice.id, None)]
    reproject_ctx = job_ctx(sessionmaker, cipher, hevy_client, f"hevy-reproject:{alice.id}:*:1")
    assert await hevy_reproject(reproject_ctx, alice.id, None) == "reprojected"

    rows = await rows_of(sessionmaker, alice.id)
    unlinked = {
        r["hevy_workout_id"]: r["skipped"]["no_link"]
        for r in rows["hevy_workouts"]
        if "no_link" in r["skipped"]
    }
    assert unlinked == {workout.id: 1}
    projected = sum(int(r["projected_sets"]) for r in rows["hevy_workouts"])
    assert projected == len(rows["workout_sets"]) > 0
    assert await hevy_sync_templates(templates_ctx, alice.id) == "synced"
    assert queue.reprojections == [(alice.id, None)]  # `T-GONE` still has no link


async def test_an_old_history_queues_no_coach_job_and_sends_no_message(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """R6: a year of history is not news. The import writes through the repositories, with the
    worker's own queue: no coach job, no notification, no message."""
    await _connected(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1)
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, queue=app.state.job_queue)
    assert await hevy_backfill(ctx, alice.id) == "finished"
    assert len((await rows_of(sessionmaker, alice.id))["hevy_workouts"]) == 40
    assert await queued(app) == []
    async with sessionmaker() as session:
        assert await session.scalar(select(func.count()).select_from(Notification)) == 0


async def test_the_first_import_queues_no_summary(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """P9.15 spec item 6, R5: a workout the first import inserts is history, also one that ended
    five minutes before the import ran; only the webhook and the incremental sync queue a
    summary. With the worker's own queue: nothing queued, nothing claimed."""
    await _connected(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1)
    ended = NOW - timedelta(minutes=5)
    account = fake_hevy.account_number(1)
    account.workouts = {
        RECENT: FakeWorkout(
            id=RECENT,
            title="Push",
            start_time=ended - timedelta(hours=1),
            end_time=ended,
            created_at=ended,
            updated_at=ended,
            exercises=[FakeExercise(0, template("79D0BB3A"), [FakeSet(0, "normal", 60, 8)])],
        )
    }
    account.deleted.clear()
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, queue=app.state.job_queue)

    assert await hevy_backfill(ctx, alice.id) == "finished"

    stored = (await rows_of(sessionmaker, alice.id))["hevy_workouts"]
    assert [r["hevy_workout_id"] for r in stored] == [RECENT]
    assert await queued(app) == []
    async with sessionmaker() as session:
        assert await session.scalar(select(func.count()).select_from(Notification)) == 0


async def test_two_users_import_only_their_own_history(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    fake_clock: FakeClock,
) -> None:
    """ADR 0035: one Hevy id in both accounts, with other contents; alice's copy is the newer
    one and is imported first. Each user's rows hold only their own history."""
    await _connected(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1)
    await _connected(sessionmaker, cipher, hevy_client, fake_hevy, bob, 2)
    first, second = fake_hevy.account_number(1), fake_hevy.account_number(2)
    shared = list(first.workouts)[-1]
    changes = [
        {"action": "add", "account": 2, "id": shared, "title": "Bob's copy"},
        {"action": "edit", "account": 1, "id": shared, "title": "Alice's copy"},
    ]
    for change in changes:
        answer = await fake_hevy_client.post("/_control/workouts", json=change)
        assert answer.status_code == 200, answer.text
        fake_clock.advance(timedelta(hours=1))

    for user in (alice, bob):
        assert await hevy_backfill(_ctx(sessionmaker, cipher, hevy_client, user), user.id) == (
            "finished"
        )

    expected = {alice.id: (first, "Alice's copy"), bob.id: (second, "Bob's copy")}
    ids = {}
    for user_id, (account, title) in expected.items():
        rows = await rows_of(sessionmaker, user_id)
        raws = {r["hevy_workout_id"]: r for r in rows["hevy_workouts"]}
        assert set(raws) == set(account.workouts), user_id
        notes = {w["id"]: w["notes"] for w in rows["workouts"]}
        assert raws[shared]["raw"]["title"] == title
        assert notes[raws[shared]["workout_id"]] == title
        # Every set of the user's hangs on one of the user's own workouts.
        assert {s["workout_id"] for s in rows["workout_sets"]} <= set(notes), user_id
        ids[user_id] = set(raws)
    assert ids[alice.id] & ids[bob.id] == {shared}


# ---------------------------------------------------------------- logs and metrics


async def test_the_job_s_log_lines(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    await _connected(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1)
    account = fake_hevy.account_number(1)
    # A user's own words: the titles of their workouts and a description.
    description = "Felt slow after the night shift"
    edit = {"action": "edit", "id": next(iter(account.workouts)), "description": description}
    assert (await fake_hevy_client.post("/_control/workouts", json=edit)).status_code == 200
    words = {w.title for w in account.workouts.values()} | {description}

    captured = structlog.testing.LogCapture()
    old = structlog.get_config()
    structlog.configure(processors=[structlog.contextvars.merge_contextvars, captured])
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, backfill_pages=3)
    try:
        with pytest.raises(Retry):
            await hevy_backfill(ctx, alice.id)
        assert await hevy_backfill(ctx, alice.id) == "finished"
    finally:
        structlog.configure(**old)

    (yielded,) = [e for e in captured.entries if e["event"] == "hevy_backfill_yielded"]
    (finished,) = [e for e in captured.entries if e["event"] == "hevy_backfill_finished"]
    for line in (yielded, finished):
        assert (line["log_level"], line["job_id"], line["job_name"], line["user_id"]) == (
            "info",
            f"hevy-backfill:{alice.id}",
            "hevy_backfill",
            alice.id,
        )
    pages = ("page", "page_count", "pages")
    assert [tuple(line[name] for name in pages) for line in (yielded, finished)] == [
        (3, PAGES, 3),
        (PAGES, PAGES, 2),
    ]
    counts = ("updated", "deleted", "unchanged", "stale")
    totals = {name: yielded[name] + finished[name] for name in counts}
    # 40 workouts, and the seed's deleted workout, which was never seen.
    assert totals == {"updated": 40, "deleted": 0, "unchanged": 1, "stale": 0}
    assert sum(yielded[name] for name in counts) == 30
    assert not [e for e in captured.entries if any(word in repr(e) for word in words)]


def _runs(outcome: str) -> float:
    labels = {"kind": "backfill", "outcome": outcome}
    return REGISTRY.get_sample_value("hevy_sync_total", labels) or 0.0


def _metric(name: str, labels: dict[str, str]) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


async def test_the_metrics(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
) -> None:
    carol = await create_user(sessionmaker, "carol@example.com")  # no connection
    await _connected(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1)
    await _connect(sessionmaker, cipher, fake_hevy, bob, 2)
    outcomes = ("finished", "yielded", "paused", "deferred", "skipped", "error")
    before = {outcome: _runs(outcome) for outcome in outcomes}
    updated = _metric("hevy_workouts_applied_total", {"event": "updated"})
    skipped = _metric("hevy_sets_skipped_total", {"reason": "not_projected_type"})

    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, backfill_pages=4)
    with pytest.raises(Retry):
        await hevy_backfill(ctx, alice.id)
    assert await hevy_backfill(ctx, alice.id) == "finished"
    assert await hevy_backfill(ctx, alice.id) == "skipped"  # finished already
    assert await hevy_backfill(_ctx(sessionmaker, cipher, hevy_client, carol), carol.id) == (
        "skipped"
    )
    off = _ctx(sessionmaker, cipher, hevy_client, bob, enabled=False)
    assert await hevy_backfill(off, bob.id) == "paused"
    down = _ctx(sessionmaker, cipher, hevy_client, bob, access=_Failing(HevyUnavailable("x")))
    with pytest.raises(Retry):
        await hevy_backfill(down, bob.id)
    broken = _ctx(sessionmaker, cipher, hevy_client, bob, access=_Failing(RuntimeError("bad")))
    with pytest.raises(RuntimeError):
        await hevy_backfill(broken, bob.id)

    assert {outcome: _runs(outcome) - before[outcome] for outcome in outcomes} == {
        "finished": 1,
        "yielded": 1,
        "paused": 1,
        "deferred": 1,
        "skipped": 2,
        "error": 1,
    }
    assert _metric("hevy_workouts_applied_total", {"event": "updated"}) - updated == 40
    workouts = fake_hevy.account_number(1).workouts.values()
    not_projected = sum(
        len(e.sets) for w in workouts for e in w.exercises if e.template.type in NOT_PROJECTED
    )
    assert not_projected > 0
    assert _metric("hevy_sets_skipped_total", {"reason": "not_projected_type"}) - skipped == (
        not_projected
    )


# ---------------------------------------------------------------- the worker


async def _run_worker(settings: Settings) -> HevyDeps:
    """A burst worker as production builds it: the registered functions and `startup`. Returns
    what `startup` gave the Hevy jobs. No job try may fail: arq tries a job that raised again only
    after a `Retry`, so a failed try is a lost job (P9.14 part 6)."""
    worker = Worker(
        functions=WorkerSettings.functions,
        on_startup=WorkerSettings.on_startup,
        on_shutdown=WorkerSettings.on_shutdown,
        redis_settings=redis_settings(settings),
        ctx={"settings": settings},
        burst=True,
        poll_delay=0.01,
        handle_signals=False,
    )
    try:
        await worker.async_run()
    finally:
        await worker.close()
    assert worker.jobs_failed == 0
    return hevy_deps(worker.ctx)


async def test_the_worker_runs_the_queued_import_and_then_a_sync(
    app: FastAPI,
    hevy_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
) -> None:
    """Linux only: arq's `Worker.close` sends SIGUSR1. `PUT /v1/me/hevy` queues the import; the
    worker takes `HEVY_BACKFILL_PAGES_PER_JOB` from the settings: one page a run here, so the
    job yields once (a burst worker waits for the second of its yield) and then finishes. Then a
    queued incremental sync (P9.14 spec item 5) brings a change made at Hevy, with the interval
    and the overlap of the settings."""
    async with signed_in(app, alice) as api:
        assert (await api.put("/v1/me/hevy", json={"api_key": KEY_1})).status_code == 201
    yielded = _runs("yielded")
    settings = hevy_settings.model_copy(update={"hevy_backfill_pages_per_job": 1})
    # 15 workouts and one deleted: two pages.
    with run_fake_hevy(seed_workouts=15) as url:
        await _run_worker(settings.model_copy(update={"hevy_api_base_url": url}))

        rows = await rows_of(sessionmaker, alice.id)
        assert len(rows["hevy_workouts"]) == len(rows["workouts"]) == 15
        connection = await connection_of(sessionmaker, alice.id)
        assert connection is not None
        assert connection.backfill_cursor == {"page": 2, "page_count": 2}
        assert _runs("yielded") - yielded == 1
        assert await queued(app) == []

        first = rows["hevy_workouts"][0]
        async with httpx.AsyncClient(base_url=url) as fake:
            edit = {"action": "edit", "id": first["hevy_workout_id"], "title": "Edited at Hevy"}
            assert (await fake.post("/_control/workouts", json=edit)).status_code == 200
        assert await app.state.job_queue.enqueue_hevy_sync(alice.id) is True
        changes = {"hevy_sync_interval_minutes": 30, "hevy_events_overlap_minutes": 90}
        deps = await _run_worker(settings.model_copy(update={"hevy_api_base_url": url, **changes}))

    assert (deps.sync_interval_minutes, deps.events_overlap) == (30, timedelta(minutes=90))
    rows = await rows_of(sessionmaker, alice.id)
    assert [w["notes"] for w in rows["workouts"] if w["id"] == first["workout_id"]] == [
        "Edited at Hevy"
    ]
    assert await queued(app) == []
    # No kept result: a new key can queue the import again at once, and the cron's next slot or
    # P9.15's webhook the sync.
    assert await app.state.job_queue.enqueue_hevy_backfill(alice.id) is True
    assert await app.state.job_queue.enqueue_hevy_sync(alice.id) is True
