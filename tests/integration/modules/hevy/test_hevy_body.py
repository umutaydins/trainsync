"""P9.16 spec item 2 (ADR 0040, "Body measurements"): `hevy_sync_body` against fake_hevy.
Acceptance: importing twice gives the same rows, a changed value one updated row and a nulled
value no row (row 1); the row keeps the user's local date for a user in UTC+3 and one in UTC-8
(row 3). Every page is read until one read has finished, then the newest `HEVY_BODY_PAGES` pages
while page 1 comes newest first (A3); what a read no longer holds goes, within what it read (A4);
a value that cannot be stored is skipped (A5); the write takes the user's connection first (R4).
fake_hevy's order is a setting of the fake, never Hevy's."""

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
import structlog
from arq import Retry
from arq.worker import Worker
from fastapi import FastAPI
from prometheus_client import REGISTRY
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from fake_hevy.state import FakeHevyState
from tests.conftest import FAKE_HEVY_BASE_URL
from tests.support.accounts import Account, signed_in
from tests.support.fake_server import run_fake_hevy
from tests.support.hevy import NOW, Recorder, fake_backed_client
from tests.support.hevy_body import body_rows_of, change_body
from tests.support.hevy_connections import KEY_1, KEY_2, connect_hevy, connection_of, queued
from tests.support.hevy_links import job_ctx
from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import redis_settings
from trainsync.core.settings import Settings
from trainsync.entrypoints.worker.settings import WorkerSettings
from trainsync.integrations.hevy.budget import Allowance, Priority
from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.errors import HevyCircuitOpen, HevyRateLimited, HevyUnavailable
from trainsync.modules.auth.models import User
from trainsync.modules.body.models import BodyMeasurement
from trainsync.modules.hevy.access import HevyAccess
from trainsync.modules.hevy.models import HevyConnection, HevyStatus
from trainsync.modules.hevy.repository import HevyConnectionRepository
from trainsync.modules.hevy.tasks import HevyDeps, hevy_deps, hevy_disconnect, hevy_sync_body
from trainsync.modules.stats.models import UserDataVersion

ENDPOINT = "/v1/body_measurements"
# fake_hevy seeds an entry every 14 days for a year, weight and body fat: 3 pages of 10.
SEEDED = 27
ISTANBUL = "Europe/Istanbul"  # UTC+3
LOS_ANGELES = "America/Los_Angeles"  # UTC-8 in December
Stored = set[tuple[str, date, Decimal]]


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


def _pages(sent: list[httpx.Request]) -> list[int]:
    return [int(r.url.params["page"]) for r in sent if r.url.path == ENDPOINT]


def _ctx(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    user: Account,
    **kwargs: Any,
) -> dict[str, Any]:
    return job_ctx(sessionmaker, cipher, hevy_client, f"hevy-body:{user.id}", **kwargs)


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


async def _set_zone(
    sessionmaker: async_sessionmaker[AsyncSession], user: Account, zone: str
) -> None:
    async with sessionmaker.begin() as session:
        await session.execute(update(User).where(User.id == user.id).values(timezone=zone))


async def _set_synced(
    sessionmaker: async_sessionmaker[AsyncSession], user: Account, value: datetime | None
) -> None:
    async with sessionmaker.begin() as session:
        await session.execute(
            update(HevyConnection)
            .where(HevyConnection.user_id == user.id)
            .values(body_synced_at=value)
        )


async def _synced_at(
    sessionmaker: async_sessionmaker[AsyncSession], user: Account
) -> datetime | None:
    connection = await connection_of(sessionmaker, user.id)
    assert connection is not None
    return connection.body_synced_at


async def _version(sessionmaker: async_sessionmaker[AsyncSession], user: Account) -> int:
    async with sessionmaker() as session:
        found = await session.scalar(
            select(UserDataVersion.version).where(UserDataVersion.user_id == user.id)
        )
    return int(found or 0)


def _fake_values(fake_hevy: FakeHevyState, number: int) -> Stored:
    """The account's weights and body fats as the read is to store them."""
    found: Stored = set()
    for entry in fake_hevy.account_number(number).measurements.values():
        for kind, value in (("weight", entry.weight_kg), ("body_fat_pct", entry.fat_percent)):
            if value is not None:
                found.add((kind, entry.date, Decimal(str(value)).quantize(Decimal("0.01"))))
    return found


async def _stored(
    sessionmaker: async_sessionmaker[AsyncSession], user: Account, zone: str = "UTC"
) -> Stored:
    """The user's Hevy rows as (kind, local date, value)."""
    rows = await body_rows_of(sessionmaker, user.id)
    assert {(r["source"], r["source_name"]) for r in rows} <= {("hevy", "Hevy")}
    local = ZoneInfo(zone)
    return {(r["kind"], r["measured_at"].astimezone(local).date(), r["value"]) for r in rows}


def _dates(fake_hevy: FakeHevyState, number: int) -> list[date]:
    return sorted(fake_hevy.account_number(number).measurements)


def _runs(outcome: str) -> float:
    return REGISTRY.get_sample_value("hevy_sync_total", {"kind": "body", "outcome": outcome}) or 0.0


def _line(entries: list[dict[str, Any]], name: str) -> dict[str, Any]:
    (line,) = [e for e in entries if e["event"] == name]
    return line


def _counts(line: dict[str, Any]) -> dict[str, Any]:
    names = ("read", "order", "pages", "inserted", "updated", "deleted", "unchanged", "skipped")
    return {name: line[name] for name in names}


# ---------------------------------------------------------------- acceptance row 1


async def test_importing_twice_gives_the_same_rows(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    sent: list[httpx.Request],
    priorities: _Priorities,
    alice: Account,
    bob: Account,
) -> None:
    """The first run reads every page at low priority; the second, a newest read, writes nothing
    and moves no data version."""
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    await _connect(sessionmaker, cipher, fake_hevy, bob, 2)
    synced = _runs("synced")

    assert await hevy_sync_body(_ctx(sessionmaker, cipher, hevy_client, alice), alice.id) == (
        "synced"
    )
    assert _pages(sent) == [1, 2, 3]
    assert set(priorities.seen) == {"low"}
    expected = _fake_values(fake_hevy, 1)
    assert len(expected) == 2 * SEEDED
    assert await _stored(sessionmaker, alice) == expected
    assert await _synced_at(sessionmaker, alice) == NOW
    rows = await body_rows_of(sessionmaker, alice.id)
    version = await _version(sessionmaker, alice)

    sent.clear()
    again = _ctx(sessionmaker, cipher, hevy_client, alice, body_pages=1)
    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync_body(again, alice.id) == "synced"
    assert _pages(sent) == [1]
    assert _counts(_line(entries, "hevy_body_synced")) == {
        "read": "newest",
        "order": "newest_first",
        "pages": 1,
        "inserted": 0,
        "updated": 0,
        "deleted": 0,
        "unchanged": 20,
        "skipped": 0,
    }
    assert await body_rows_of(sessionmaker, alice.id) == rows
    assert await _version(sessionmaker, alice) == version
    assert await body_rows_of(sessionmaker, bob.id) == []
    assert _runs("synced") - synced == 2


async def test_a_changed_value_updates_one_row(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    alice: Account,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    assert await hevy_sync_body(_ctx(sessionmaker, cipher, hevy_client, alice), alice.id) == (
        "synced"
    )
    before = {r["id"]: r for r in await body_rows_of(sessionmaker, alice.id)}
    newest = _dates(fake_hevy, 1)[-1]
    fat = fake_hevy.account_number(1).measurements[newest].fat_percent
    await change_body(
        fake_hevy_client, action="put", date=newest.isoformat(), weight_kg=101.3, fat_percent=fat
    )

    again = _ctx(sessionmaker, cipher, hevy_client, alice, body_pages=1)
    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync_body(again, alice.id) == "synced"
    line = _counts(_line(entries, "hevy_body_synced"))
    assert (line["inserted"], line["updated"], line["deleted"], line["unchanged"]) == (0, 1, 0, 19)
    after = {r["id"]: r for r in await body_rows_of(sessionmaker, alice.id)}
    assert after.keys() == before.keys()
    changed = [i for i in after if after[i] != before[i]]
    assert [(after[i]["kind"], after[i]["value"]) for i in changed] == [
        ("weight", Decimal("101.30"))
    ]
    assert after[changed[0]]["measured_at"] == before[changed[0]]["measured_at"]


async def test_a_nulled_value_removes_its_row(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    alice: Account,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    assert await hevy_sync_body(_ctx(sessionmaker, cipher, hevy_client, alice), alice.id) == (
        "synced"
    )
    before = await body_rows_of(sessionmaker, alice.id)
    newest = _dates(fake_hevy, 1)[-1]
    fat = fake_hevy.account_number(1).measurements[newest].fat_percent
    await change_body(
        fake_hevy_client, action="put", date=newest.isoformat(), weight_kg=None, fat_percent=fat
    )

    again = _ctx(sessionmaker, cipher, hevy_client, alice, body_pages=1)
    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync_body(again, alice.id) == "synced"
    assert _counts(_line(entries, "hevy_body_synced"))["deleted"] == 1
    gone = {r["id"] for r in before if r["kind"] == "weight" and r["measured_at"].date() == newest}
    assert len(gone) == 1
    assert await body_rows_of(sessionmaker, alice.id) == [r for r in before if r["id"] not in gone]


async def test_an_entry_gone_from_the_list_takes_its_rows_with_it(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    alice: Account,
) -> None:
    """A4: a newest read removes what it no longer holds from its oldest date on; an older entry
    deleted at Hevy goes with the next read of every page."""
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    assert await hevy_sync_body(_ctx(sessionmaker, cipher, hevy_client, alice), alice.id) == (
        "synced"
    )
    dates = _dates(fake_hevy, 1)
    for day in (dates[-1], dates[0]):
        await change_body(fake_hevy_client, action="delete", date=day.isoformat())
    expected = await _stored(sessionmaker, alice)

    newest = _ctx(sessionmaker, cipher, hevy_client, alice, body_pages=1)
    assert await hevy_sync_body(newest, alice.id) == "synced"
    recent = {row for row in expected if row[1] == dates[-1]}
    assert len(recent) == 2
    assert await _stored(sessionmaker, alice) == expected - recent

    await _set_synced(sessionmaker, alice, None)
    assert await hevy_sync_body(newest, alice.id) == "synced"
    old = {row for row in expected if row[1] == dates[0]}
    assert len(old) == 2
    assert (
        await _stored(sessionmaker, alice)
        == expected - recent - old
        == (_fake_values(fake_hevy, 1))
    )


# ---------------------------------------------------------------- acceptance row 3


async def test_the_row_keeps_the_local_date_for_a_user_in_utc_plus_3_and_one_in_utc_minus_8(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    alice: Account,
    bob: Account,
) -> None:
    await _set_zone(sessionmaker, alice, ISTANBUL)
    await _set_zone(sessionmaker, bob, LOS_ANGELES)
    for user, number in ((alice, 1), (bob, 2)):
        await _connect(sessionmaker, cipher, fake_hevy, user, number)
        await change_body(fake_hevy_client, action="clear", account=number)
    day = "2026-12-01"
    await change_body(fake_hevy_client, action="put", date=day, weight_kg=70.4, fat_percent=18.0)
    await change_body(fake_hevy_client, action="put", account=2, date=day, weight_kg=88.2)

    for user in (alice, bob):
        ctx = _ctx(sessionmaker, cipher, hevy_client, user)
        assert await hevy_sync_body(ctx, user.id) == "synced"

    noon = {alice.id: "2026-12-01T09:00:00Z", bob.id: "2026-12-01T20:00:00Z"}
    expected = {
        alice.id: {("weight", 70.4), ("body_fat_pct", 18.0)},
        bob.id: {("weight", 88.2)},
    }
    for user in (alice, bob):
        rows = await body_rows_of(sessionmaker, user.id)
        at = datetime.fromisoformat(noon[user.id])
        assert {(r["kind"], float(r["value"]), r["measured_at"]) for r in rows} == {
            (kind, value, at) for kind, value in expected[user.id]
        }
        async with signed_in(app, user) as api:
            listed = await api.get("/v1/body/measurements", params={"from": day, "to": day})
            trend = await api.get("/v1/body/trend", params={"from": day, "to": day})
        assert (listed.status_code, trend.status_code) == (200, 200)
        assert {
            (i["kind"], i["value"], i["measured_at"], i["source"], i["source_name"])
            for i in listed.json()["items"]
        } == {(kind, value, noon[user.id], "hevy", "Hevy") for kind, value in expected[user.id]}
        assert [p["date"] for p in trend.json()["points"]] == [day]


# ---------------------------------------------------------------- what a run reads (A3, Q2)


@pytest.mark.parametrize(
    ("order", "pages", "read", "seen"),
    [
        ("newest_first", [1], "newest", "newest_first"),
        ("oldest_first", [1, 2, 3], "all", "other"),
    ],
)
async def test_the_order_of_page_1_decides_what_a_daily_run_reads(
    order: str,
    pages: list[int],
    read: str,
    seen: str,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    sent: list[httpx.Request],
    alice: Account,
) -> None:
    configured = await fake_hevy_client.post("/_control/config", json={"body_order": order})
    assert configured.status_code == 200
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    assert await hevy_sync_body(_ctx(sessionmaker, cipher, hevy_client, alice), alice.id) == (
        "synced"
    )
    assert _pages(sent) == [1, 2, 3]
    added = _dates(fake_hevy, 1)[-1] + timedelta(days=7)
    await change_body(fake_hevy_client, action="put", date=added.isoformat(), weight_kg=77.7)

    sent.clear()
    daily = _ctx(sessionmaker, cipher, hevy_client, alice, body_pages=1)
    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync_body(daily, alice.id) == "synced"
    assert _pages(sent) == pages
    line = _line(entries, "hevy_body_synced")
    assert (line["read"], line["order"], line["pages"], line["page_count"]) == (
        read,
        seen,
        len(pages),
        3,
    )
    assert ("weight", added, Decimal("77.70")) in await _stored(sessionmaker, alice)
    assert await _stored(sessionmaker, alice) == _fake_values(fake_hevy, 1)


class _Failing(HevyAccess):
    """Every call fails with `error`, as the client raises it."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    async def call[T](
        self, user_id: int, request: Callable[[HevyClient, SecretStr], Awaitable[T]]
    ) -> T:
        raise self.error


async def test_a_first_read_that_did_not_finish_is_read_in_full_next_time(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    sent: list[httpx.Request],
    alice: Account,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    limited = HevyRateLimited(NOW + timedelta(seconds=90))
    deferred = _ctx(sessionmaker, cipher, hevy_client, alice, access=_Failing(limited))
    with pytest.raises(Retry):
        await hevy_sync_body(deferred, alice.id)
    assert await body_rows_of(sessionmaker, alice.id) == []
    assert await _synced_at(sessionmaker, alice) is None

    later = _ctx(sessionmaker, cipher, hevy_client, alice, body_pages=1)
    assert await hevy_sync_body(later, alice.id) == "synced"
    assert _pages(sent) == [1, 2, 3]
    assert await _stored(sessionmaker, alice) == _fake_values(fake_hevy, 1)


# ---------------------------------------------------------------- outcomes (R5)


@pytest.mark.parametrize(
    ("error", "defer"),
    [
        (HevyRateLimited(NOW + timedelta(seconds=90)), timedelta(seconds=91)),
        (HevyCircuitOpen(NOW + timedelta(seconds=30)), timedelta(seconds=31)),
        (HevyUnavailable("timeout"), timedelta(seconds=60)),
    ],
    ids=["rate limited", "breaker open", "hevy down"],
)
async def test_a_rate_limit_or_the_open_breaker_defers_and_an_outage_waits_a_minute(
    error: Exception,
    defer: timedelta,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    alice: Account,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    deferred = _runs("deferred")
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, access=_Failing(error))
    with structlog.testing.capture_logs() as entries, pytest.raises(Retry) as raised:
        await hevy_sync_body(ctx, alice.id)
    assert raised.value.defer_score == defer.total_seconds() * 1000
    assert await body_rows_of(sessionmaker, alice.id) == []
    assert _runs("deferred") - deferred == 1
    line = _line(entries, "hevy_body_deferred")
    assert {k: v for k, v in line.items() if k != "event"} == {
        "log_level": "info",
        "user_id": alice.id,
        "error": type(error).__name__,
        "resume_at": (NOW + defer).isoformat(),
    }


@pytest.mark.parametrize(
    ("case", "outcome"),
    [
        ("hevy off", "paused"),
        ("key refused", "paused"),
        ("disconnecting", "skipped"),
        ("no connection", "skipped"),
    ],
)
async def test_paused_without_a_working_key_and_skipped_without_a_connection(
    case: str,
    outcome: str,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    sent: list[httpx.Request],
    alice: Account,
) -> None:
    """No request is made and nothing is written."""
    status = {"key refused": HevyStatus.INVALID, "disconnecting": HevyStatus.DISCONNECTING}
    if case != "no connection":
        await _connect(
            sessionmaker, cipher, fake_hevy, alice, 1, status.get(case, HevyStatus.ACTIVE)
        )
    before = _runs(outcome)
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, enabled=case != "hevy off")
    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync_body(ctx, alice.id) == outcome
    assert sent == []
    assert await body_rows_of(sessionmaker, alice.id) == []
    assert _runs(outcome) - before == 1
    line = _line(entries, "hevy_body_paused")
    assert {k: v for k, v in line.items() if k != "event"} == {
        "log_level": "info",
        "user_id": alice.id,
        "outcome": outcome,
    }


async def test_an_unexpected_error_fails_the_run_and_is_counted(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    alice: Account,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    errors = _runs("error")
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, access=_Failing(RuntimeError("bad")))
    with pytest.raises(RuntimeError):
        await hevy_sync_body(ctx, alice.id)
    assert _runs("error") - errors == 1
    assert await body_rows_of(sessionmaker, alice.id) == []
    assert await _synced_at(sessionmaker, alice) is None


# ---------------------------------------------------------------- users, lines, locks


async def test_one_user_s_run_never_touches_another_user_s_rows(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    alice: Account,
    bob: Account,
) -> None:
    """Both accounts hold the same dates with other values, so the same keys: each user's reads
    of every page, newest reads and removals leave the other's rows as they were."""
    users = ((alice, 1), (bob, 2))
    assert _dates(fake_hevy, 1) == _dates(fake_hevy, 2)
    assert _fake_values(fake_hevy, 1) != _fake_values(fake_hevy, 2)
    for user, number in users:
        await _connect(sessionmaker, cipher, fake_hevy, user, number)
        ctx = _ctx(sessionmaker, cipher, hevy_client, user)
        assert await hevy_sync_body(ctx, user.id) == "synced"
    for (user, number), (other, _) in (users, users[::-1]):
        theirs = await body_rows_of(sessionmaker, other.id)
        dates = _dates(fake_hevy, number)
        for day in (dates[-1], dates[0]):
            await change_body(
                fake_hevy_client, action="delete", account=number, date=day.isoformat()
            )
        newest = _ctx(sessionmaker, cipher, hevy_client, user, body_pages=1)
        assert await hevy_sync_body(newest, user.id) == "synced"
        assert await body_rows_of(sessionmaker, other.id) == theirs
        await _set_synced(sessionmaker, user, None)
        assert await hevy_sync_body(newest, user.id) == "synced"
        assert await body_rows_of(sessionmaker, other.id) == theirs
        assert await _stored(sessionmaker, user) == _fake_values(fake_hevy, number)


async def test_the_line_holds_counts_and_no_date_or_value(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    alice: Account,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    newest = _dates(fake_hevy, 1)[-1]
    # A weight of 0 cannot be stored: skipped (A5); the body fat of that entry is written.
    await change_body(
        fake_hevy_client, action="put", date=newest.isoformat(), weight_kg=0.0, fat_percent=19.4
    )
    captured = structlog.testing.LogCapture()
    old = structlog.get_config()
    structlog.configure(processors=[structlog.contextvars.merge_contextvars, captured])
    try:
        ctx = _ctx(sessionmaker, cipher, hevy_client, alice)
        assert await hevy_sync_body(ctx, alice.id) == "synced"
    finally:
        structlog.configure(**old)

    assert _line(captured.entries, "hevy_body_synced") == {
        "event": "hevy_body_synced",
        "log_level": "info",
        "job_id": f"hevy-body:{alice.id}",
        "job_name": "hevy_sync_body",
        "user_id": alice.id,
        "read": "all",
        "order": "newest_first",
        "pages": 3,
        "page_count": 3,
        "entries": SEEDED,
        "inserted": 2 * SEEDED - 1,
        "updated": 0,
        "deleted": 0,
        "unchanged": 0,
        "skipped": 1,
    }
    values = {str(v) for _, _, v in _fake_values(fake_hevy, 1)}
    dates = {d.isoformat() for d in _dates(fake_hevy, 1)}
    assert not [e for e in captured.entries if any(t in repr(e) for t in values | dates)]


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


async def test_a_disconnect_between_the_read_and_the_write_writes_nothing(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    alice: Account,
) -> None:
    """One page, so the disconnect comes after the read's last call (a later call would find no
    key and pause the run)."""
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    await change_body(fake_hevy_client, action="clear")
    await change_body(fake_hevy_client, action="put", date="2026-12-01", weight_kg=70.4)
    inner = HevyAccess(sessionmaker, cipher, hevy_client, enabled=True)
    access = _DisconnectedMeanwhile(inner, sessionmaker)
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice, access=access)
    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync_body(ctx, alice.id) == "skipped"
    assert await body_rows_of(sessionmaker, alice.id) == []
    assert _line(entries, "hevy_body_paused")["outcome"] == "skipped"
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert (connection.status, connection.body_synced_at) == (HevyStatus.DISCONNECTING, None)


@contextmanager
def _statements(engine: AsyncEngine) -> Iterator[list[str]]:
    seen: list[str] = []

    def record(*args: Any) -> None:
        seen.append(args[2])  # (connection, cursor, statement, parameters, context, many)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


def _first(seen: list[str], *parts: str) -> int:
    """The first statement with every part; past the end when there is none."""
    return next(
        (i for i, statement in enumerate(seen) if all(p in statement for p in parts)), len(seen)
    )


async def test_the_write_takes_the_user_s_connection_first(
    engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    alice: Account,
) -> None:
    """R4 and ADR 0040, "One user's Hevy writers take turns": the connection `FOR NO KEY
    UPDATE`, then the zone, the rows, the removal and `body_synced_at`."""
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    with _statements(engine) as seen:
        ctx = _ctx(sessionmaker, cipher, hevy_client, alice)
        assert await hevy_sync_body(ctx, alice.id) == "synced"

    lock = _first(seen, "FROM hevy_connections", "FOR NO KEY UPDATE")
    order = [
        lock,
        _first(seen, "FROM users"),
        _first(seen, "INSERT INTO body_measurements"),
        _first(seen, "DELETE FROM body_measurements"),
        _first(seen, "UPDATE hevy_connections", "body_synced_at"),
    ]
    assert order == sorted(order)
    assert order[-1] < len(seen)
    assert lock < _first(seen, BodyMeasurement.__tablename__)
    assert await _synced_at(sessionmaker, alice) == NOW


# ---------------------------------------------------------------- connect, reconnect, worker


async def test_a_reconnect_reads_every_page_again(
    app: FastAPI,
    redis: Redis,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    sent: list[httpx.Request],
    alice: Account,
    bob: Account,
) -> None:
    """R6 and A18: the connect queues the read; a disconnect removes the rows and the connection
    with its `body_synced_at`, so the reconnect's read takes every page again. Bob's rows stay."""
    await _connect(sessionmaker, cipher, fake_hevy, bob, 2)
    assert await hevy_sync_body(_ctx(sessionmaker, cipher, hevy_client, bob), bob.id) == "synced"
    theirs = await body_rows_of(sessionmaker, bob.id)
    body = ("hevy_sync_body", (alice.id,), f"hevy-body:{alice.id}")
    async with signed_in(app, alice) as api:
        assert (await api.put("/v1/me/hevy", json={"api_key": KEY_1})).status_code == 201
        assert body in await queued(app)
        daily = _ctx(sessionmaker, cipher, hevy_client, alice, body_pages=1)
        assert await hevy_sync_body(daily, alice.id) == "synced"
        assert await _stored(sessionmaker, alice) == _fake_values(fake_hevy, 1)
        assert await _synced_at(sessionmaker, alice) == NOW

        assert (await api.delete("/v1/me/hevy")).status_code == 202
        disconnect = job_ctx(sessionmaker, cipher, hevy_client, f"hevy-disconnect:{alice.id}")
        assert await hevy_disconnect(disconnect, alice.id) == "removed"
        assert await body_rows_of(sessionmaker, alice.id) == []
        await redis.flushdb()  # the connect's jobs ran and are gone from Redis

        assert (await api.put("/v1/me/hevy", json={"api_key": KEY_1})).status_code == 201
    assert body in await queued(app)
    assert await _synced_at(sessionmaker, alice) is None
    sent.clear()
    assert await hevy_sync_body(daily, alice.id) == "synced"
    assert _pages(sent) == [1, 2, 3]
    assert await _stored(sessionmaker, alice) == _fake_values(fake_hevy, 1)
    assert await body_rows_of(sessionmaker, bob.id) == theirs


async def _run_worker(settings: Settings) -> HevyDeps:
    """A burst worker as production builds it: the registered functions and `startup`. No job try
    may fail: arq tries a job that raised again only after a `Retry` (P9.14 part 6)."""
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


async def test_the_worker_runs_the_connect_s_jobs_side_by_side_and_then_a_daily_read(
    app: FastAPI,
    hevy_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
) -> None:
    """Linux only: arq's `Worker.close` sends SIGUSR1. The connect queues the import, the
    template sync and the body read of one user, and one worker runs them side by side: no try
    fails, and every entry of the fake is a row. Then a value changed at Hevy: a daily read with
    `HEVY_BODY_PAGES` 1 from the settings updates its one row."""
    async with signed_in(app, alice) as api:
        assert (await api.put("/v1/me/hevy", json={"api_key": KEY_1})).status_code == 201
    changes = {"hevy_backfill_pages_per_job": 1, "hevy_body_pages": 1}
    with run_fake_hevy(seed_workouts=15) as url:
        settings = hevy_settings.model_copy(update={"hevy_api_base_url": url, **changes})
        deps = await _run_worker(settings)
        assert deps.body_pages == 1
        assert await queued(app) == []
        rows = await body_rows_of(sessionmaker, alice.id)
        assert len(rows) == 2 * SEEDED
        assert await _synced_at(sessionmaker, alice) is not None

        async with httpx.AsyncClient(base_url=url) as fake:
            listed = await fake.get(ENDPOINT, headers={"api-key": KEY_1})
            assert listed.status_code == 200
            newest = listed.json()["body_measurements"][0]
            put = {"action": "put", "date": newest["date"], "weight_kg": 101.3}
            await change_body(fake, **put, fat_percent=newest["fat_percent"])
        assert await app.state.job_queue.enqueue_hevy_sync_body(alice.id) is True
        await _run_worker(settings)

    after = {r["id"]: r for r in await body_rows_of(sessionmaker, alice.id)}
    before = {r["id"]: r for r in rows}
    assert after.keys() == before.keys()
    assert [(after[i]["kind"], after[i]["value"]) for i in after if after[i] != before[i]] == [
        ("weight", Decimal("101.30"))
    ]
    assert await queued(app) == []
    # No kept result: the next connect or the next day's run queues the read again at once.
    assert await app.state.job_queue.enqueue_hevy_sync_body(alice.id) is True
