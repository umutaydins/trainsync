"""P9.13, second criterion: syncing the fake's templates twice creates each link and each custom
exercise once (ADR 0040, "Exercise links, in detail"). Also: a later sync refreshes Hevy's values
and nothing else, each user gets their own links, and the job pauses, defers or skips without
writing."""

import asyncio
import dataclasses
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
import structlog
from arq import Retry
from arq.worker import Worker
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_hevy.state import FakeHevyState
from tests.support.accounts import Account, signed_in
from tests.support.fake_server import run_fake_hevy
from tests.support.hevy import NOW, ManualClock
from tests.support.hevy_connections import KEY_1, KEY_2, connect_hevy, hevy_requests
from tests.support.hevy_links import (
    builtin_id,
    exercises_of,
    job_ctx,
    link_template,
    links_of,
    slug_of,
)
from tests.support.hevy_workouts import hevy_set, hevy_workout_with, rows_of
from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import redis_settings
from trainsync.core.settings import Settings
from trainsync.entrypoints.worker.settings import WorkerSettings
from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.errors import HevyCircuitOpen, HevyRateLimited, HevyUnavailable
from trainsync.integrations.hevy.models import Workout
from trainsync.modules.hevy.access import HevyAccess
from trainsync.modules.hevy.apply import apply_updated
from trainsync.modules.hevy.models import HevyStatus, LinkOrigin
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.hevy.tasks import hevy_reproject, hevy_sync_templates

# What the first sync gives each template of fake_hevy's first account (Plan 3.3).
EXPECTED: dict[str, tuple[str, str | None]] = {
    "79D0BB3A": ("builtin", "bench-press"),
    "D04AC939": ("builtin", "back-squat"),
    "C6272009": ("builtin", "deadlift"),
    "55E6546F": ("builtin", "barbell-row"),
    "392887AA": ("builtin", "push-up"),
    "1B2B1E7C": ("builtin", "pull-up"),
    "2C37EC5E": ("pending", None),
    "C6C9B8A0": ("pending", None),
    "FA4E0009": ("pending", None),
    "AC1BB830": ("untracked", None),
    "50C613D0": ("pending", None),
    "900001": ("created", "hevy-900001"),
}
LANDMINE = {
    "slug": "hevy-900001",
    "name": "Landmine Press",
    "primary_muscle": "shoulders",
    "secondary_muscles": ["triceps"],
    "equipment": "machine",
    "movement_pattern": None,
    "is_custom": True,
}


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


def _ctx(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    user: Account,
    **kwargs: Any,
) -> dict[str, Any]:
    return job_ctx(sessionmaker, cipher, hevy_client, f"hevy-templates:{user.id}", **kwargs)


async def _origins(
    sessionmaker: async_sessionmaker[AsyncSession], user: Account
) -> dict[str, tuple[object, str | None]]:
    links = await links_of(sessionmaker, user.id)
    return {
        template_id: (link["origin"], await slug_of(sessionmaker, link["exercise_id"]))
        for template_id, link in links.items()
    }


def _without_ids(exercises: list[dict[str, object]]) -> list[dict[str, object]]:
    return [{k: v for k, v in e.items() if k != "id"} for e in exercises]


async def test_the_first_run_links_every_template_of_the_fake(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice)
    assert await hevy_sync_templates(ctx, alice.id) == "synced"

    assert await _origins(sessionmaker, alice) == EXPECTED
    links = await links_of(sessionmaker, alice.id)
    account = fake_hevy.account_number(1)
    for template in fake_hevy.templates(account):
        link = links[template.id]
        assert (
            link["hevy_title"],
            link["hevy_type"],
            link["hevy_primary_muscle"],
            link["hevy_secondary_muscles"],
            link["hevy_equipment"],
        ) == (
            template.title,
            template.type,
            template.primary_muscle_group,
            list(template.secondary_muscle_groups),
            template.equipment,
        ), template.id
        assert link["updated_at"] == NOW
    assert _without_ids(await exercises_of(sessionmaker, alice.id)) == [LANDMINE]


async def test_a_second_run_changes_no_row(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    clock = ManualClock()
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, clock=clock)
    assert await hevy_sync_templates(ctx, alice.id) == "synced"
    links = await links_of(sessionmaker, alice.id)
    exercises = await exercises_of(sessionmaker, alice.id)

    clock.advance(timedelta(days=1))
    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync_templates(ctx, alice.id) == "synced"

    assert await links_of(sessionmaker, alice.id) == links
    assert await exercises_of(sessionmaker, alice.id) == exercises
    (line,) = [e for e in entries if e["event"] == "hevy_templates_synced"]
    assert (line["templates"], line["added"], line["refreshed"], line["created"]) == (12, 0, 0, 0)


async def test_two_runs_at_once_end_in_the_same_rows(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice)
    outcomes = await asyncio.gather(
        hevy_sync_templates(ctx, alice.id), hevy_sync_templates(ctx, alice.id)
    )
    assert outcomes == ["synced", "synced"]
    assert await _origins(sessionmaker, alice) == EXPECTED
    assert _without_ids(await exercises_of(sessionmaker, alice.id)) == [LANDMINE]


async def test_a_manual_link_survives_the_sync(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """The user's choice holds, also when Hevy's values of the template change."""
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice)
    bench = await builtin_id(sessionmaker, "bench-press")
    await link_template(
        sessionmaker, alice.id, "900001", origin=LinkOrigin.MANUAL, exercise_id=bench
    )
    account = fake_hevy.account_number(1)
    account.templates["900001"] = dataclasses.replace(
        account.templates["900001"], title="Landmine Press (Kneeling)", primary_muscle_group="chest"
    )

    assert await hevy_sync_templates(ctx, alice.id) == "synced"

    link = (await links_of(sessionmaker, alice.id))["900001"]
    assert (link["origin"], link["exercise_id"]) == ("manual", bench)
    assert (link["hevy_title"], link["hevy_primary_muscle"]) == (
        "Landmine Press (Kneeling)",
        "chest",
    )
    assert await exercises_of(sessionmaker, alice.id) == []  # nothing made for a linked template


async def test_a_renamed_template_refreshes_its_title_only(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    clock = ManualClock()
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, clock=clock)
    assert await hevy_sync_templates(ctx, alice.id) == "synced"
    before = await links_of(sessionmaker, alice.id)
    exercises = await exercises_of(sessionmaker, alice.id)
    account = fake_hevy.account_number(1)
    account.templates["900001"] = dataclasses.replace(
        account.templates["900001"], title="Landmine Press (Kneeling)"
    )

    clock.advance(timedelta(hours=2))
    assert await hevy_sync_templates(ctx, alice.id) == "synced"

    after = await links_of(sessionmaker, alice.id)
    renamed = {
        **before["900001"],
        "hevy_title": "Landmine Press (Kneeling)",
        "updated_at": clock.now,
    }
    assert after == {**before, "900001": renamed}
    assert await exercises_of(sessionmaker, alice.id) == exercises  # its name stays the user's


async def test_a_template_gone_from_the_list_keeps_its_link(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice)
    assert await hevy_sync_templates(ctx, alice.id) == "synced"
    before = await links_of(sessionmaker, alice.id)
    del fake_hevy.account_number(1).templates["900001"]

    assert await hevy_sync_templates(ctx, alice.id) == "synced"

    assert await links_of(sessionmaker, alice.id) == before
    assert _without_ids(await exercises_of(sessionmaker, alice.id)) == [LANDMINE]


async def test_each_user_gets_their_own_links(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    await _connect(sessionmaker, cipher, fake_hevy, bob, 2)
    bob_ctx = _ctx(sessionmaker, cipher, hevy_client, bob)
    assert await hevy_sync_templates(bob_ctx, bob.id) == "synced"
    # A link of bob's for the template id of alice's own template: it must not count as hers.
    await link_template(sessionmaker, bob.id, "900001", origin=LinkOrigin.MANUAL)
    bob_links = await links_of(sessionmaker, bob.id)
    bob_exercises = await exercises_of(sessionmaker, bob.id)

    alice_ctx = _ctx(sessionmaker, cipher, hevy_client, alice)
    assert await hevy_sync_templates(alice_ctx, alice.id) == "synced"
    assert await hevy_sync_templates(alice_ctx, alice.id) == "synced"

    assert await _origins(sessionmaker, alice) == EXPECTED
    assert _without_ids(await exercises_of(sessionmaker, alice.id)) == [LANDMINE]
    bob_expected = {k: v for k, v in EXPECTED.items() if k != "900001"}
    bob_expected |= {"900002": ("created", "hevy-900002"), "900001": ("manual", None)}
    assert await _origins(sessionmaker, bob) == bob_expected
    assert await links_of(sessionmaker, bob.id) == bob_links
    assert await exercises_of(sessionmaker, bob.id) == bob_exercises


async def test_no_request_without_an_active_connection(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1, status=HevyStatus.INVALID)
    with structlog.testing.capture_logs() as entries:
        outcome = await hevy_sync_templates(
            _ctx(sessionmaker, cipher, hevy_client, alice), alice.id
        )
    assert outcome == "paused"
    assert await hevy_requests(fake_hevy_client) == 0
    assert await links_of(sessionmaker, alice.id) == {}
    assert [e["event"] for e in entries if e["event"].startswith("hevy_templates")] == [
        "hevy_templates_paused"
    ]


class _Failing(HevyAccess):
    """Every call fails with `error`, as the client raises it."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    async def call[T](
        self, user_id: int, request: Callable[[HevyClient, SecretStr], Awaitable[T]]
    ) -> T:
        raise self.error


@pytest.mark.parametrize(
    ("error", "defer"),
    [
        (HevyRateLimited(NOW + timedelta(seconds=90)), timedelta(seconds=91)),
        (HevyCircuitOpen(NOW + timedelta(seconds=30)), timedelta(seconds=31)),
        (HevyUnavailable("timeout"), timedelta(seconds=60)),
    ],
    ids=["rate limited", "breaker open", "hevy down"],
)
async def test_rate_limit_breaker_and_outage_defer_the_job(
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
    with pytest.raises(Retry) as deferred:
        await hevy_sync_templates(ctx, alice.id)
    assert deferred.value.defer_score == defer.total_seconds() * 1000
    assert await links_of(sessionmaker, alice.id) == {}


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


async def test_a_disconnect_before_the_write_stores_nothing(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    inner = HevyAccess(sessionmaker, cipher, hevy_client, enabled=True)
    access = _DisconnectedMeanwhile(inner, sessionmaker)
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, access=access)
    assert await hevy_sync_templates(ctx, alice.id) == "skipped"
    assert await links_of(sessionmaker, alice.id) == {}
    assert await exercises_of(sessionmaker, alice.id) == []


async def test_the_job_s_log_lines(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    captured = structlog.testing.LogCapture()
    old = structlog.get_config()
    structlog.configure(processors=[structlog.contextvars.merge_contextvars, captured])
    try:
        await hevy_sync_templates(_ctx(sessionmaker, cipher, hevy_client, alice), alice.id)
    finally:
        structlog.configure(**old)
    (line,) = [e for e in captured.entries if e["event"] == "hevy_templates_synced"]
    assert line["log_level"] == "info"
    assert (line["job_id"], line["job_name"], line["user_id"]) == (
        f"hevy-templates:{alice.id}",
        "hevy_sync_templates",
        alice.id,
    )
    counts = ("pages", "templates", "added", "refreshed", "created", "untracked", "pending")
    assert {name: line[name] for name in counts} == {
        "pages": 1,
        "templates": 12,
        "added": 12,
        "refreshed": 0,
        "created": 1,
        "untracked": 1,
        "pending": 4,
    }
    # A user wrote the title of their own template: it is never logged.
    assert not [e for e in captured.entries if "Landmine Press" in repr(e)]


class _Reprojections:
    """Records the re-projections queued; any other job fails the test."""

    def __init__(self) -> None:
        self.queued: list[tuple[int, str | None]] = []

    async def enqueue_hevy_reproject(
        self, user_id: int, template_id: str | None, changed_at: datetime
    ) -> bool:
        self.queued.append((user_id, template_id))
        return True


async def test_sets_without_a_link_queue_one_reprojection_once_their_link_exists(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """P9.14, R10 and A19: a workout imported before its template had a link is repaired by one
    re-projection that the template sync queues after it wrote the link; a template that still
    has none queues nothing again, and another user's sets never count."""
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    await _connect(sessionmaker, cipher, fake_hevy, bob, 2)
    # Bob has a set whose template has a link now: his, not alice's.
    bobs = hevy_workout_with("0d3c2b1a-0000-4000-8000-0000000000b0", [("C6272009", [hevy_set(0)])])
    await apply_updated(sessionmaker, bob.id, Workout.model_validate(bobs), NOW)
    await link_template(sessionmaker, bob.id, "C6272009", origin=LinkOrigin.PENDING)
    queue = _Reprojections()
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, queue=queue)
    assert await hevy_sync_templates(ctx, alice.id) == "synced"
    assert queue.queued == []

    # A template made at Hevy after that sync, and one that is in no list at all.
    account = fake_hevy.account_number(1)
    account.templates["900003"] = dataclasses.replace(
        account.templates["900001"], id="900003", title="Cable Fly"
    )
    workout = hevy_workout_with(
        "0d3c2b1a-0000-4000-8000-0000000000a1",
        [("900003", [hevy_set(0, weight_kg=20, reps=12)]), ("T-GONE", [hevy_set(0)])],
    )
    await apply_updated(sessionmaker, alice.id, Workout.model_validate(workout), NOW)
    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync_templates(ctx, alice.id) == "synced"
    assert queue.queued == [(alice.id, None)]
    (line,) = [e for e in entries if e["event"] == "hevy_reproject_queued"]
    assert {k: v for k, v in line.items() if k != "event"} == {
        "log_level": "info",
        "user_id": alice.id,
        "reproject_enqueued": True,
    }

    reproject_ctx = job_ctx(sessionmaker, cipher, hevy_client, f"hevy-reproject:{alice.id}:*:1")
    assert await hevy_reproject(reproject_ctx, alice.id, None) == "reprojected"
    rows = await rows_of(sessionmaker, alice.id)
    assert [(r["projected_sets"], r["skipped"]) for r in rows["hevy_workouts"]] == [
        (1, {"no_link": 1})
    ]

    assert await hevy_sync_templates(ctx, alice.id) == "synced"
    assert queue.queued == [(alice.id, None)]  # `T-GONE` still has no link: nothing to repair


async def _run_worker(settings: Settings) -> None:
    """A burst worker as production builds it: the registered functions and `startup`. No job try
    may fail: arq tries a job that raised again only after a `Retry`, so a failed try is a lost
    job (P9.14 part 6)."""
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


async def test_the_worker_runs_the_queued_template_sync(
    app: FastAPI,
    hevy_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
) -> None:
    """Linux only: arq's `Worker.close` sends SIGUSR1. No job here may defer (a burst worker
    waits for deferred jobs too). The connect also queues the first import (P9.14): the account
    has no workout, so the import resolves no `pending` link and this stays a test of the
    template sync."""
    async with signed_in(app, alice) as api:
        assert (await api.put("/v1/me/hevy", json={"api_key": KEY_1})).status_code == 201
    with run_fake_hevy(seed_workouts=0) as url:
        await _run_worker(hevy_settings.model_copy(update={"hevy_api_base_url": url}))
    assert await _origins(sessionmaker, alice) == EXPECTED
    # No kept result: the daily run or a new key can queue the sync again at once.
    assert await app.state.job_queue.enqueue_hevy_sync_templates(alice.id) is True
