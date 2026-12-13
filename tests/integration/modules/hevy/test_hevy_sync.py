"""P9.14 spec item 5: the incremental sync, `hevy_sync`, against fake_hevy (ADR 0040, "Sync by
events"). Acceptance: a set removed or a weight changed at Hevy, and the next sync shows exactly the
new sets; a workout deleted at Hevy, and it is gone. Besides: the sync reads since its last start
less the overlap, at high priority, every page; it reads nothing while the first import runs; an
older event and the same event twice change nothing; an edit and a delete in one read end deleted;
one user's sync writes nothing of another user's; it queues no coach job, sends no message and
logs no title."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
import structlog
from arq import Retry
from fastapi import FastAPI
from prometheus_client import REGISTRY
from pydantic import SecretStr
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_hevy.seed import FakeExercise, FakeSet, FakeTemplate, FakeWorkout, template
from fake_hevy.state import FakeHevyState
from fake_strava.clock import FakeClock
from tests.conftest import FAKE_HEVY_BASE_URL
from tests.support.accounts import Account, create_user
from tests.support.hevy import NOW, ManualClock, Recorder, fake_backed_client
from tests.support.hevy_connections import (
    KEY_1,
    KEY_2,
    connect_hevy,
    connection_of,
    hevy_requests,
    queued,
)
from tests.support.hevy_links import builtin_id, job_ctx
from tests.support.hevy_workouts import hevy_workout_json, rows_of
from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import ArqJobQueue, hevy_templates_job_id
from trainsync.core.settings import Settings
from trainsync.integrations.hevy.budget import Allowance, Priority
from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.errors import HevyCircuitOpen, HevyRateLimited, HevyUnavailable
from trainsync.integrations.hevy.models import WorkoutEventsPage
from trainsync.modules.hevy.access import HevyAccess
from trainsync.modules.hevy.models import HevyConnection, HevyStatus
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.hevy.tasks import hevy_backfill, hevy_sync, hevy_sync_templates
from trainsync.modules.notifications.models import Notification
from trainsync.modules.stats.models import UserDataVersion
from trainsync.modules.training.client_ids import client_id

EVENTS = "/v1/workouts/events"
BENCH = template("79D0BB3A")  # in the committed map: the built-in bench press
SQUAT = template("D04AC939")  # the built-in squat
W1, W2, W3 = (f"0d3c2b1a-0000-4000-8000-00000000005{n}" for n in (1, 2, 3))
NEW = "0d3c2b1a-0000-4000-8000-0000000000e1"
# The import runs at NOW, which becomes `events_since`; the sync runs a slot later. fake_hevy's
# clock is at 12:00 on the same day, so a change made at Hevy after the import is at 12:10.
SYNC_AT = NOW + timedelta(minutes=15)


def _workout(
    workout_id: str, day: int, exercises: list[FakeExercise], title: str = "Push"
) -> FakeWorkout:
    """A workout from 17:00 to 18:00 on that day of October 2026, saved a minute later."""
    start = datetime(2026, 10, day, 17, 0, tzinfo=UTC)
    saved = start + timedelta(hours=1, minutes=1)
    return FakeWorkout(
        id=workout_id,
        title=title,
        start_time=start,
        end_time=start + timedelta(hours=1),
        created_at=saved,
        updated_at=saved,
        exercises=exercises,
    )


def _alice_s_history() -> dict[str, FakeWorkout]:
    return {
        W1: _workout(
            W1,
            10,
            [
                FakeExercise(
                    0,
                    BENCH,
                    [
                        FakeSet(0, "warmup", 40, 10),
                        FakeSet(1, "normal", 60, 8),
                        FakeSet(2, "normal", 62.5, 6),
                    ],
                )
            ],
        ),
        W2: _workout(
            W2,
            12,
            [FakeExercise(0, SQUAT, [FakeSet(0, "normal", 100, 5), FakeSet(1, "normal", 100, 5)])],
            "Legs",
        ),
        W3: _workout(
            W3,
            14,
            [
                FakeExercise(0, BENCH, [FakeSet(0, "normal", 62.5, 5)]),
                FakeExercise(1, SQUAT, [FakeSet(0, "normal", 105, 3)]),
            ],
        ),
    }


def _bob_s_history() -> dict[str, FakeWorkout]:
    """One Hevy workout id in both accounts, with other contents (ADR 0035)."""
    return {W1: _workout(W1, 11, [FakeExercise(0, SQUAT, [FakeSet(0, "normal", 80, 8)])], "Legs")}


@dataclass
class _Priorities(Recorder):
    """A permissive budget that records the priority of every call."""

    seen: list[Priority] = field(default_factory=list)

    async def allow(self, priority: Priority) -> Allowance:
        self.seen.append(priority)
        return Allowance(True)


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


async def _imported(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    user: Account,
    number: int,
    history: dict[str, FakeWorkout],
) -> None:
    """The user connected to the fake's `number`-th account, which holds `history`, with the
    links of a template sync and the first import finished at NOW."""
    account = fake_hevy.account_number(number)
    account.workouts = history
    account.deleted.clear()
    await _connect(sessionmaker, cipher, fake_hevy, user, number)
    templates = job_ctx(sessionmaker, cipher, hevy_client, f"hevy-templates:{user.id}")
    assert await hevy_sync_templates(templates, user.id) == "synced"
    backfill = job_ctx(sessionmaker, cipher, hevy_client, f"hevy-backfill:{user.id}")
    assert await hevy_backfill(backfill, user.id) == "finished"


def _ctx(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    user: Account,
    **kwargs: Any,
) -> dict[str, Any]:
    kwargs.setdefault("clock", lambda: SYNC_AT)
    return job_ctx(sessionmaker, cipher, hevy_client, f"hevy-sync:{user.id}", **kwargs)


async def _set_import_state(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, **values: object
) -> None:
    async with sessionmaker.begin() as session:
        await session.execute(
            update(HevyConnection).where(HevyConnection.user_id == user_id).values(**values)
        )


async def _finished(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> None:
    """The state a finished first import leaves, without importing."""
    await _set_import_state(
        sessionmaker,
        user_id,
        backfill_started_at=NOW,
        backfill_cursor={"page": 1, "page_count": 1},
        backfill_finished_at=NOW,
        events_since=NOW,
        last_synced_at=NOW,
    )


async def _sync_state(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int
) -> tuple[datetime | None, datetime | None]:
    connection = await connection_of(sessionmaker, user_id)
    assert connection is not None
    return connection.events_since, connection.last_synced_at


def _workout_id(rows: dict[str, list[dict[str, object]]], hevy_workout_id: str) -> object:
    (found,) = [r for r in rows["hevy_workouts"] if r["hevy_workout_id"] == hevy_workout_id]
    return found["workout_id"]


def _without(
    rows: dict[str, list[dict[str, object]]], hevy_workout_id: str
) -> dict[str, list[dict[str, object]]]:
    """The rows of every other Hevy workout."""
    workout_id = _workout_id(rows, hevy_workout_id)
    return {
        "workouts": [r for r in rows["workouts"] if r["id"] != workout_id],
        "workout_sets": [r for r in rows["workout_sets"] if r["workout_id"] != workout_id],
        "hevy_workouts": [r for r in rows["hevy_workouts"] if r["workout_id"] != workout_id],
    }


async def _sets(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, workout_id: object
) -> dict[uuid.UUID, tuple[object, ...]]:
    """The workout's sets by client id: exercise, index, reps, weight, warm-up, time."""
    rows = (await rows_of(sessionmaker, user_id))["workout_sets"]
    return {
        row["client_id"]: (
            row["exercise_id"],
            row["set_index"],
            row["reps"],
            row["weight_kg"],
            row["is_warmup"],
            row["completed_at"],
        )
        for row in rows
        if row["workout_id"] == workout_id
    }


async def _version(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> int:
    async with sessionmaker() as session:
        found = await session.scalar(
            select(UserDataVersion.version).where(UserDataVersion.user_id == user_id)
        )
    return int(found or 0)


class _Feed(HevyAccess):
    """Answers the events requests of a run from these pages of events, as the client parses
    them: the run reads every page."""

    def __init__(self, *pages: list[dict[str, object]]) -> None:
        self.pages = [
            WorkoutEventsPage.model_validate(
                {"page": number, "page_count": len(pages), "events": events}
            )
            for number, events in enumerate(pages, start=1)
        ]

    async def call[T](
        self, user_id: int, request: Callable[[HevyClient, SecretStr], Awaitable[T]]
    ) -> T:
        return await request(self, SecretStr("unused"))  # type: ignore[arg-type]

    async def workout_events(
        self, key: SecretStr, since: datetime, page: int = 1, *, priority: Priority = "low"
    ) -> WorkoutEventsPage:
        return self.pages[page - 1]


def _synced_line(entries: list[dict[str, Any]]) -> dict[str, Any]:
    (line,) = [e for e in entries if e["event"] == "hevy_synced"]
    return line


# ---------------------------------------------------------------- changes at Hevy


async def test_a_removed_set_and_a_changed_weight_show_exactly_the_new_sets(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
    fake_clock: FakeClock,
) -> None:
    await _imported(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1, _alice_s_history())
    bench = await builtin_id(sessionmaker, "bench-press")
    before = await rows_of(sessionmaker, alice.id)
    # In the Hevy app: the first working set removed, the one after it numbered down and heavier.
    fake_clock.advance(timedelta(minutes=10))
    workout = fake_hevy.account_number(1).workouts[W1]
    workout.exercises[0].sets = [FakeSet(0, "warmup", 40, 10), FakeSet(1, "normal", 65, 6)]
    workout.updated_at = fake_clock.now()

    assert await hevy_sync(_ctx(sessionmaker, cipher, hevy_client, alice), alice.id) == "synced"

    after = await rows_of(sessionmaker, alice.id)
    w1 = _workout_id(after, W1)
    # Two slots over the hour now; the id of the last position is gone.
    assert await _sets(sessionmaker, alice.id, w1) == {
        client_id(f"hevy:{W1}:0:0"): (
            bench,
            0,
            10,
            Decimal("40.00"),
            True,
            datetime(2026, 10, 10, 17, 30, tzinfo=UTC),
        ),
        client_id(f"hevy:{W1}:0:1"): (
            bench,
            1,
            6,
            Decimal("65.00"),
            False,
            datetime(2026, 10, 10, 18, 0, tzinfo=UTC),
        ),
    }
    (raw,) = [r for r in after["hevy_workouts"] if r["hevy_workout_id"] == W1]
    assert (raw["hevy_updated_at"], raw["projected_sets"], raw["synced_at"]) == (
        fake_clock.now(),
        2,
        SYNC_AT,
    )
    # Every other row as it was, the workout's own row included.
    assert _without(after, W1) == _without(before, W1)
    assert after["workouts"] == before["workouts"]


async def test_a_deleted_workout_leaves_no_row(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    fake_clock: FakeClock,
) -> None:
    await _imported(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1, _alice_s_history())
    before = await rows_of(sessionmaker, alice.id)
    fake_clock.advance(timedelta(minutes=10))
    deleted = await fake_hevy_client.post("/_control/workouts", json={"action": "delete", "id": W2})
    assert deleted.status_code == 200, deleted.text

    assert await hevy_sync(_ctx(sessionmaker, cipher, hevy_client, alice), alice.id) == "synced"

    assert await rows_of(sessionmaker, alice.id) == _without(before, W2)


async def test_an_older_event_changes_nothing(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await _imported(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1, _alice_s_history())
    before = await rows_of(sessionmaker, alice.id)
    older = fake_hevy.account_number(1).workouts[W1].to_json()
    older["title"] = "An older copy"
    older["exercises"][0]["sets"][1]["weight_kg"] = 20
    older["updated_at"] = "2026-10-10T18:00:00Z"  # the stored copy was saved at 18:01
    access = _Feed([{"type": "updated", "workout": older}])
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, access=access)

    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync(ctx, alice.id) == "synced"

    assert await rows_of(sessionmaker, alice.id) == before
    assert _synced_line(entries)["stale"] == 1


async def test_the_same_event_twice_changes_nothing(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
    fake_clock: FakeClock,
) -> None:
    """The overlap reads the last changes again at the next run."""
    await _imported(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1, _alice_s_history())
    fake_clock.advance(timedelta(minutes=10))
    workout = fake_hevy.account_number(1).workouts[W1]
    workout.exercises[0].sets[1].weight_kg = 65
    workout.updated_at = fake_clock.now()
    clock = ManualClock(SYNC_AT)
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, clock=clock)
    assert await hevy_sync(ctx, alice.id) == "synced"
    rows = await rows_of(sessionmaker, alice.id)
    version = await _version(sessionmaker, alice.id)

    clock.advance(timedelta(minutes=15))
    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync(ctx, alice.id) == "synced"

    line = _synced_line(entries)
    assert (line["events"], line["updated"], line["unchanged"]) == (1, 0, 1)
    assert await rows_of(sessionmaker, alice.id) == rows  # `synced_at` included
    assert await _version(sessionmaker, alice.id) == version  # no trigger fired


@pytest.mark.parametrize("pages", [1, 2], ids=["one page", "two pages"])
async def test_an_edit_and_a_delete_in_one_read_end_deleted(
    pages: int,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """A16: Hevy gives its feed newest first. A feed that holds both events of a workout edited
    and then deleted ends deleted, also when the two events are on two pages: the run reads every
    page before it applies anything, oldest first."""
    await _imported(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1, _alice_s_history())
    before = await rows_of(sessionmaker, alice.id)
    deleted = {"type": "deleted", "id": NEW, "deleted_at": "2026-10-17T11:50:00Z"}
    edited = {
        "type": "updated",
        "workout": hevy_workout_json(NEW, updated_at="2026-10-17T11:30:00Z"),
    }
    access = _Feed([deleted, edited]) if pages == 1 else _Feed([deleted], [edited])
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, access=access)

    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync(ctx, alice.id) == "synced"

    assert await rows_of(sessionmaker, alice.id) == before
    line = _synced_line(entries)
    assert (line["pages"], line["events"], line["updated"], line["deleted"]) == (pages, 2, 1, 1)


# ---------------------------------------------------------------- what the sync reads


class _Slow(HevyAccess):
    """Calls Hevy; each answer takes five minutes on the jobs' clock."""

    def __init__(self, inner: HevyAccess, clock: ManualClock) -> None:
        self.inner = inner
        self.clock = clock

    async def call[T](
        self, user_id: int, request: Callable[[HevyClient, SecretStr], Awaitable[T]]
    ) -> T:
        answer = await self.inner.call(user_id, request)
        self.clock.advance(timedelta(minutes=5))
        return answer


async def test_the_sync_reads_since_its_last_start_less_the_overlap(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
    sent: list[httpx.Request],
    priorities: _Priorities,
) -> None:
    """docs/research/hevy-builtin-template-ids.md, implication 6: `since` on every call, and an
    overlap, since whether Hevy compares it inclusively is not known. High priority: the syncs
    keep the last fifth of the shared budget the first imports leave (ADR 0040, "Budget")."""
    await _imported(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1, _alice_s_history())
    sent.clear()
    priorities.seen.clear()
    clock = ManualClock(SYNC_AT)
    inner = HevyAccess(sessionmaker, cipher, hevy_client, enabled=True)
    overlap = timedelta(minutes=90)  # not the default: the job takes it from the worker
    ctx = _ctx(
        sessionmaker,
        cipher,
        hevy_client,
        alice,
        clock=clock,
        access=_Slow(inner, clock),
        events_overlap=overlap,
    )

    assert await hevy_sync(ctx, alice.id) == "synced"
    # From the run's start, not its end: what Hevy saved while it read is read again next time.
    assert await _sync_state(sessionmaker, alice.id) == (SYNC_AT, SYNC_AT + timedelta(minutes=5))
    clock.now = SYNC_AT + timedelta(minutes=15)
    assert await hevy_sync(ctx, alice.id) == "synced"

    events = [dict(r.url.params) for r in sent if r.url.path == EVENTS]
    assert events == [
        # The import's start (NOW, 12:07) less 90 minutes, then the first sync's (12:22).
        {"page": "1", "pageSize": "10", "since": "2026-10-17T10:37:00Z"},
        {"page": "1", "pageSize": "10", "since": "2026-10-17T10:52:00Z"},
    ]
    assert priorities.seen == ["high", "high"]


class _AheadMeanwhile(HevyAccess):
    """Calls Hevy; meanwhile another run of the sync stored a later start."""

    def __init__(
        self, inner: HevyAccess, sessionmaker: async_sessionmaker[AsyncSession], ahead: datetime
    ) -> None:
        self.inner = inner
        self.sessionmaker = sessionmaker
        self.ahead = ahead

    async def call[T](
        self, user_id: int, request: Callable[[HevyClient, SecretStr], Awaitable[T]]
    ) -> T:
        answer = await self.inner.call(user_id, request)
        await _set_import_state(self.sessionmaker, user_id, events_since=self.ahead)
        return answer


async def test_events_since_never_moves_back(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    await _finished(sessionmaker, alice.id)
    ahead = SYNC_AT + timedelta(hours=1)
    inner = HevyAccess(sessionmaker, cipher, hevy_client, enabled=True)
    ctx = _ctx(
        sessionmaker, cipher, hevy_client, alice, access=_AheadMeanwhile(inner, sessionmaker, ahead)
    )

    assert await hevy_sync(ctx, alice.id) == "synced"

    assert await _sync_state(sessionmaker, alice.id) == (ahead, SYNC_AT)


@pytest.mark.parametrize(
    "state",
    [
        {
            "backfill_started_at": NOW - timedelta(hours=1),
            "backfill_cursor": {"page": 2, "page_count": 5},
        },
        {"backfill_started_at": None, "backfill_cursor": None},  # as `PUT /v1/me/hevy` left it
    ],
    ids=["running", "never started"],
)
async def test_no_sync_while_the_first_import_runs(
    state: dict[str, object],
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    """A15: the sync reads nothing and queues the import, so an import whose job was lost goes on
    from its cursor within one interval. The import's job id keeps one."""
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    await _set_import_state(sessionmaker, alice.id, **state)
    before = await connection_of(sessionmaker, alice.id)
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, queue=app.state.job_queue)

    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync(ctx, alice.id) == "import_pending"
        assert await hevy_sync(ctx, alice.id) == "import_pending"

    assert await queued(app) == [("hevy_backfill", (alice.id,), f"hevy-backfill:{alice.id}")]
    assert await hevy_requests(fake_hevy_client) == 0
    after = await connection_of(sessionmaker, alice.id)
    assert before is not None
    assert after is not None
    assert (after.backfill_cursor, after.events_since, after.last_synced_at) == (
        before.backfill_cursor,
        None,
        None,
    )
    lines = [e for e in entries if e["event"] == "hevy_sync_import_pending"]
    assert [(e["log_level"], e["user_id"], e["backfill_enqueued"]) for e in lines] == [
        ("info", alice.id, True),
        ("info", alice.id, False),
    ]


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
    [
        ("hevy off", "paused"),
        ("key refused", "paused"),
        ("disconnected meanwhile", "skipped"),
        ("disconnected meanwhile, nothing new", "skipped"),
    ],
    ids=["hevy off", "key refused", "disconnected meanwhile", "disconnected, nothing new"],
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
    """Nothing is written; while Hevy is off or the key is refused no request is made. A change at
    Hevy waits in the feed. A connection being removed is not written, also when the feed held
    nothing new."""
    status = HevyStatus.INVALID if case == "key refused" else HevyStatus.ACTIVE
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1, status=status)
    await _finished(sessionmaker, alice.id)
    if not case.endswith("nothing new"):
        edit = {"action": "edit", "id": next(iter(fake_hevy.account_number(1).workouts))}
        assert (await fake_hevy_client.post("/_control/workouts", json=edit)).status_code == 200
    kwargs: dict[str, Any] = {"enabled": case != "hevy off"}
    if case.startswith("disconnected meanwhile"):
        inner = HevyAccess(sessionmaker, cipher, hevy_client, enabled=True)
        kwargs["access"] = _DisconnectedMeanwhile(inner, sessionmaker)
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, **kwargs)
    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync(ctx, alice.id) == outcome

    if outcome == "paused":
        assert await hevy_requests(fake_hevy_client) == 0
    assert await rows_of(sessionmaker, alice.id) == {
        "workouts": [],
        "workout_sets": [],
        "hevy_workouts": [],
    }
    assert await _sync_state(sessionmaker, alice.id) == (NOW, NOW)
    (line,) = [e for e in entries if e["event"] == "hevy_workouts_paused"]
    assert (line["log_level"], line["user_id"], line["kind"]) == ("info", alice.id, "incremental")


@pytest.mark.parametrize(
    ("error", "defer"),
    [
        (HevyRateLimited(SYNC_AT + timedelta(seconds=90)), timedelta(seconds=91)),
        (HevyCircuitOpen(SYNC_AT + timedelta(seconds=30)), timedelta(seconds=31)),
        (HevyUnavailable("timeout"), timedelta(seconds=60)),
    ],
    ids=["rate limited", "breaker open", "hevy down"],
)
async def test_rate_limit_breaker_and_outage_defer_the_sync(
    error: Exception,
    defer: timedelta,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    await _finished(sessionmaker, alice.id)
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, access=_Failing(error))
    with structlog.testing.capture_logs() as entries, pytest.raises(Retry) as deferred:
        await hevy_sync(ctx, alice.id)
    assert deferred.value.defer_score == defer.total_seconds() * 1000
    assert await _sync_state(sessionmaker, alice.id) == (NOW, NOW)
    (line,) = [e for e in entries if e["event"] == "hevy_workouts_deferred"]
    assert {k: v for k, v in line.items() if k != "event"} == {
        "log_level": "info",
        "user_id": alice.id,
        "kind": "incremental",
        "error": type(error).__name__,
        "resume_at": (SYNC_AT + defer).isoformat(),
    }


# ---------------------------------------------------------------- users, messages, logs


async def test_one_user_s_sync_writes_nothing_of_another_user_s(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
    fake_clock: FakeClock,
) -> None:
    """ADR 0035: both changed their workout of one Hevy id at Hevy; only alice's sync runs."""
    await _imported(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1, _alice_s_history())
    await _imported(sessionmaker, cipher, hevy_client, fake_hevy, bob, 2, _bob_s_history())
    fake_clock.advance(timedelta(minutes=10))
    for number in (1, 2):
        workout = fake_hevy.account_number(number).workouts[W1]
        workout.title = f"Edited at account {number}"
        workout.updated_at = fake_clock.now()
    bob_s_rows = await rows_of(sessionmaker, bob.id)
    bob_s_state = await _sync_state(sessionmaker, bob.id)

    assert await hevy_sync(_ctx(sessionmaker, cipher, hevy_client, alice), alice.id) == "synced"

    alice_s_rows = await rows_of(sessionmaker, alice.id)
    w1 = _workout_id(alice_s_rows, W1)
    assert [w["notes"] for w in alice_s_rows["workouts"] if w["id"] == w1] == [
        "Edited at account 1"
    ]
    assert await _sync_state(sessionmaker, alice.id) == (SYNC_AT, SYNC_AT)
    assert await rows_of(sessionmaker, bob.id) == bob_s_rows
    assert await _sync_state(sessionmaker, bob.id) == bob_s_state == (NOW, NOW)


async def test_the_sync_queues_no_coach_job_and_sends_no_message(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    fake_clock: FakeClock,
) -> None:
    """R6: the sync writes through the repositories, with the worker's own queue: no coach job,
    no notification, no message. The one job is the summary of the new workout, which ended
    within `HEVY_SUMMARY_MAX_AGE_MINUTES` (P9.15): queued by name, sent by its own job."""
    await _imported(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1, _alice_s_history())
    fake_clock.advance(timedelta(minutes=10))
    for change in ({"action": "add", "id": NEW}, {"action": "edit", "id": W1, "title": "Push+"}):
        assert (await fake_hevy_client.post("/_control/workouts", json=change)).status_code == 200
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, queue=app.state.job_queue)

    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync(ctx, alice.id) == "synced"

    assert _synced_line(entries)["updated"] == 2
    new_id = _workout_id(await rows_of(sessionmaker, alice.id), NEW)
    assert await queued(app) == [("notify_hevy_workout", (new_id,), f"notify-hevy:{new_id}")]
    async with sessionmaker() as session:
        assert await session.scalar(select(func.count()).select_from(Notification)) == 0


async def test_the_job_s_log_lines(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    fake_clock: FakeClock,
) -> None:
    await _imported(sessionmaker, cipher, hevy_client, fake_hevy, alice, 1, _alice_s_history())
    fake_clock.advance(timedelta(minutes=10))
    # A user's own words: a title and a description of a workout.
    words = ("Heavy singles", "Felt slow after the night shift")
    changes = [
        {"action": "edit", "id": W1, "title": words[0], "description": words[1]},
        {"action": "delete", "id": W2},
    ]
    for change in changes:
        assert (await fake_hevy_client.post("/_control/workouts", json=change)).status_code == 200

    captured = structlog.testing.LogCapture()
    old = structlog.get_config()
    structlog.configure(processors=[structlog.contextvars.merge_contextvars, captured])
    try:
        assert await hevy_sync(_ctx(sessionmaker, cipher, hevy_client, alice), alice.id) == (
            "synced"
        )
    finally:
        structlog.configure(**old)

    line = _synced_line(captured.entries)
    assert {k: v for k, v in line.items() if k != "event"} == {
        "log_level": "info",
        "job_id": f"hevy-sync:{alice.id}",
        "job_name": "hevy_sync",
        "user_id": alice.id,
        "pages": 1,
        "events": 2,
        "updated": 1,
        "deleted": 1,
        "unchanged": 0,
        "stale": 0,
    }
    assert not [e for e in captured.entries if any(word in repr(e) for word in words)]


def _runs(outcome: str) -> float:
    labels = {"kind": "incremental", "outcome": outcome}
    return REGISTRY.get_sample_value("hevy_sync_total", labels) or 0.0


class _Queue:
    """Records the imports, the template syncs and the summaries queued; any other job fails the
    test."""

    def __init__(self) -> None:
        self.imports: list[int] = []
        self.templates: list[tuple[int, timedelta | None]] = []
        self.summaries: list[int] = []

    async def enqueue_hevy_summary(self, workout_id: int) -> bool:
        self.summaries.append(workout_id)
        return True

    async def enqueue_hevy_backfill(self, user_id: int) -> bool:
        self.imports.append(user_id)
        return True

    async def enqueue_hevy_sync_templates(
        self, user_id: int, *, defer: timedelta | None = None
    ) -> bool:
        self.templates.append((user_id, defer))
        return True


async def test_sets_without_a_link_queue_the_template_sync_a_quarter_hour_later(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """A15 (P9.14 QA finding 4): a set whose template never gets a link stays in the reads of
    every sync for the overlap; each run queues the template sync 15 minutes late under its one
    job id, so the events paths cause one template sync per user per quarter hour at most."""
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    await _finished(sessionmaker, alice.id)
    gone = FakeTemplate("T-GONE", "Gone", "weight_reps", "chest", (), "barbell")
    account = fake_hevy.account_number(1)
    account.workouts = {
        NEW: _workout(NEW, 17, [FakeExercise(0, gone, [FakeSet(0, "normal", 60, 8)])])
    }
    account.deleted.clear()
    queue = _Queue()

    assert await hevy_sync(
        _ctx(sessionmaker, cipher, hevy_client, alice, queue=queue), alice.id
    ) == ("synced")
    assert queue.templates == [(alice.id, timedelta(minutes=15))]


async def test_a_template_sync_queued_late_holds_its_job_id_while_it_waits(
    app: FastAPI, alice: Account, bob: Account
) -> None:
    """A15 against arq: while the late template sync waits, every other enqueue of the user's
    template sync is a no-op, the one `PUT /v1/me/hevy` makes included; another user's is not."""
    queue: ArqJobQueue = app.state.job_queue
    late = timedelta(minutes=15)
    before = datetime.now(UTC)

    assert await queue.enqueue_hevy_sync_templates(alice.id, defer=late) is True
    assert await queue.enqueue_hevy_sync_templates(alice.id, defer=late) is False
    assert await queue.enqueue_hevy_sync_templates(alice.id) is False
    assert await queue.enqueue_hevy_sync_templates(bob.id) is True

    score = await queue.pool.zscore("arq:queue", hevy_templates_job_id(alice.id))
    assert score is not None
    assert score >= (before + late).timestamp() * 1000
    assert sorted(await queued(app)) == sorted(
        [
            ("hevy_sync_templates", (alice.id,), hevy_templates_job_id(alice.id)),
            ("hevy_sync_templates", (bob.id,), hevy_templates_job_id(bob.id)),
        ]
    )


# ---------------------------------------------------------------- the summary (P9.15, R5)


def _recent(workout_id: str, ended: datetime, title: str = "Push") -> FakeWorkout:
    """A bench workout of an hour that ended at `ended`, saved five minutes before the run, so
    the run's read holds it whatever its age."""
    return FakeWorkout(
        id=workout_id,
        title=title,
        start_time=ended - timedelta(hours=1),
        end_time=ended,
        created_at=SYNC_AT - timedelta(minutes=5),
        updated_at=SYNC_AT - timedelta(minutes=5),
        exercises=[FakeExercise(0, BENCH, [FakeSet(0, "normal", 60, 8)])],
    )


@pytest.mark.parametrize(
    ("max_age", "ended_before", "queued_one"),
    [
        (timedelta(minutes=90), timedelta(minutes=89, seconds=59), True),
        (timedelta(minutes=90), timedelta(minutes=90), False),
        (timedelta(minutes=30), timedelta(minutes=30), False),
    ],
    ids=["just within 90", "at 90", "at 30 of a 30-minute bound"],
)
async def test_a_new_workout_gets_its_summary_only_if_it_ended_within_the_bound(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
    max_age: timedelta,
    ended_before: timedelta,
    queued_one: bool,
) -> None:
    """R5: the incremental sync queues the summary of a workout it inserted that ended less than
    `HEVY_SUMMARY_MAX_AGE_MINUTES` before the run's start (the injected clock); a workout logged
    later than that is history."""
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    await _finished(sessionmaker, alice.id)
    account = fake_hevy.account_number(1)
    account.workouts = {NEW: _recent(NEW, SYNC_AT - ended_before)}
    account.deleted.clear()
    queue = _Queue()
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, queue=queue, summary_max_age=max_age)

    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync(ctx, alice.id) == "synced"

    workout_id = _workout_id(await rows_of(sessionmaker, alice.id), NEW)
    assert queue.summaries == ([workout_id] if queued_one else [])
    lines = [e for e in entries if e["event"] == "hevy_summary_queued"]
    assert lines == (
        [
            {
                "event": "hevy_summary_queued",
                "log_level": "info",
                "user_id": alice.id,
                "workout_id": workout_id,
                "path": "sync",
                "summary_enqueued": True,
            }
        ]
        if queued_one
        else []
    )


async def test_an_edit_or_a_workout_seen_before_queues_no_summary(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """The first run inserts alice's recent workout and queues its summary; a second run reads it
    again in the overlap, a third reads it edited at Hevy: neither queues one. Bob's recent
    workout of the same id is his: alice's runs never queue it."""
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    await _connect(sessionmaker, cipher, fake_hevy, bob, 2)
    await _finished(sessionmaker, alice.id)
    recent = _recent(NEW, SYNC_AT - timedelta(minutes=10))
    for number, workout in ((1, recent), (2, _recent(NEW, SYNC_AT - timedelta(minutes=10)))):
        fake_hevy.account_number(number).workouts = {NEW: workout}
        fake_hevy.account_number(number).deleted.clear()
    queue = _Queue()
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, queue=queue)

    assert await hevy_sync(ctx, alice.id) == "synced"
    (workout_id,) = [w["id"] for w in (await rows_of(sessionmaker, alice.id))["workouts"]]
    assert queue.summaries == [workout_id]

    assert await hevy_sync(ctx, alice.id) == "synced"
    recent.title, recent.updated_at = "Push+", SYNC_AT - timedelta(minutes=1)
    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync(ctx, alice.id) == "synced"

    assert _synced_line(entries)["updated"] == 1  # the edit was applied
    assert queue.summaries == [workout_id]
    assert (await rows_of(sessionmaker, bob.id))["workouts"] == []


async def test_a_summary_queued_holds_its_job_id(app: FastAPI) -> None:
    """The webhook and the sync queue a summary under one job id per workout: a second enqueue
    while it waits is a no-op (the claim of `notify_hevy_workout` covers the rest); another
    workout's is not."""
    queue: ArqJobQueue = app.state.job_queue

    assert await queue.enqueue_hevy_summary(7) is True
    assert await queue.enqueue_hevy_summary(7) is False
    assert await queue.enqueue_hevy_summary(8) is True

    assert sorted(await queued(app)) == [
        ("notify_hevy_workout", (7,), "notify-hevy:7"),
        ("notify_hevy_workout", (8,), "notify-hevy:8"),
    ]


async def test_the_metrics(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
) -> None:
    carol = await create_user(sessionmaker, "carol@example.com")  # no connection
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    await _finished(sessionmaker, alice.id)
    await _connect(sessionmaker, cipher, fake_hevy, bob, 2)  # the import not started
    outcomes = ("synced", "import_pending", "paused", "deferred", "skipped", "error")
    before = {outcome: _runs(outcome) for outcome in outcomes}

    assert await hevy_sync(_ctx(sessionmaker, cipher, hevy_client, alice), alice.id) == "synced"
    queue = _Queue()
    pending = _ctx(sessionmaker, cipher, hevy_client, bob, queue=queue)
    assert await hevy_sync(pending, bob.id) == "import_pending"
    assert queue.imports == [bob.id]
    off = _ctx(sessionmaker, cipher, hevy_client, alice, enabled=False)
    assert await hevy_sync(off, alice.id) == "paused"
    down = _ctx(sessionmaker, cipher, hevy_client, alice, access=_Failing(HevyUnavailable("x")))
    with pytest.raises(Retry):
        await hevy_sync(down, alice.id)
    assert await hevy_sync(_ctx(sessionmaker, cipher, hevy_client, carol), carol.id) == "skipped"
    broken = _ctx(sessionmaker, cipher, hevy_client, alice, access=_Failing(RuntimeError("bad")))
    with pytest.raises(RuntimeError):
        await hevy_sync(broken, alice.id)

    assert {outcome: _runs(outcome) - before[outcome] for outcome in outcomes} == {
        outcome: 1 for outcome in outcomes
    }
