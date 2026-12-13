"""P9.12, ADR 0040: `PUT` and `GET /v1/me/hevy` against fake_hevy. A valid key connects and queues
one import, a refused key stores nothing, one Hevy account belongs to one user, and the key is in
no answer and no log line."""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import structlog
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_hevy.state import FakeHevyState
from tests.support.accounts import Account, signed_in
from tests.support.hevy import Recorder, fake_backed_client
from tests.support.hevy_connections import (
    KEY_1,
    KEY_2,
    connect_hevy,
    connection_of,
    hevy_requests,
    hevy_rows,
    key_of,
    queued,
)
from tests.support.hevy_links import job_ctx
from trainsync.core.crypto import TokenCipher
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.integrations.hevy.budget import Allowance
from trainsync.integrations.hevy.client import HevyClient
from trainsync.modules.hevy.access import HevyAccess, HevyPausedError
from trainsync.modules.hevy.dependencies import get_hevy_client
from trainsync.modules.hevy.models import HevyConnection, HevyStatus
from trainsync.modules.hevy.tasks import hevy_disconnect

PATH = "/v1/me/hevy"
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
CONNECTION_FIELDS = {
    "username",
    "status",
    "connected_at",
    "last_synced_at",
    "last_webhook_at",
    "last_error",
    "backfill_started_at",
    "backfill_finished_at",
    "exercise_links",
    "webhook_secret_set",  # P9.15
    "push_routines",  # P9.17
    "routines",  # P9.17
}
NO_LINKS = {"total": 0, "created": 0, "untracked": 0, "pending": 0}
# A value no answer and no log line may ever show.
SECRET = "hevy-key-that-must-never-come-back"


def _key(value: object) -> dict[str, object]:
    return {"api_key": value}


def _connect_jobs(
    user_id: int, *, backfill: bool = True
) -> list[tuple[str, tuple[object, ...], str]]:
    """What `PUT /v1/me/hevy` queues: the first import until it has finished, and the template
    sync (P9.13, A13) and the body read (P9.16) every time; sorted, as `sorted(await
    queued(app))` compares them."""
    jobs = [
        ("hevy_sync_templates", (user_id,), f"hevy-templates:{user_id}"),
        ("hevy_sync_body", (user_id,), f"hevy-body:{user_id}"),
    ]
    if backfill:
        jobs.append(("hevy_backfill", (user_id,), f"hevy-backfill:{user_id}"))
    return sorted(jobs)


async def _hevy_down(fake_hevy_client: httpx.AsyncClient, down: bool = True) -> None:
    rate = 1.0 if down else 0.0
    response = await fake_hevy_client.post("/_control/config", json={"error_rate": rate})
    assert response.status_code == 200


# ---------------------------------------------------------------- a valid key, a refused key


async def test_a_valid_key_connects_stores_both_rows_and_queues_one_import(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    async with signed_in(app, alice) as api:
        response = await api.put(PATH, json=_key(KEY_1))
    assert response.status_code == 201, response.text
    body = response.json()
    account = fake_hevy.account_number(1)
    assert set(body) == CONNECTION_FIELDS
    assert (body["username"], body["status"], body["last_error"]) == (
        account.username,
        "active",
        None,
    )
    assert body["backfill_started_at"] is None
    assert body["backfill_finished_at"] is None
    assert body["exercise_links"] == NO_LINKS
    assert await hevy_rows(sessionmaker, alice.id) == (1, 1)
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert connection.hevy_user_id == account.id
    assert sorted(await queued(app)) == _connect_jobs(alice.id)


async def test_a_second_put_keeps_the_state_and_queues_no_second_import(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    started = NOW - timedelta(minutes=10)
    async with signed_in(app, alice) as api:
        assert (await api.put(PATH, json=_key(KEY_1))).status_code == 201
        first = await connection_of(sessionmaker, alice.id)
        first_key = await key_of(sessionmaker, alice.id)
        async with sessionmaker.begin() as session:  # the first import is under way
            await session.execute(
                update(HevyConnection)
                .where(HevyConnection.user_id == alice.id)
                .values(
                    backfill_started_at=started,
                    backfill_cursor={"page": 3},
                    events_since=started,
                    last_synced_at=NOW,
                )
            )
        again = await api.put(PATH, json=_key(f"  {KEY_1}\n"))  # white space around is ignored
    assert again.status_code == 200, again.text
    assert again.json()["backfill_started_at"] is not None
    after = await connection_of(sessionmaker, alice.id)
    assert first is not None
    assert after is not None
    assert (
        after.connected_at,
        after.backfill_started_at,
        after.backfill_cursor,
        after.events_since,
        after.last_synced_at,
        after.status,
    ) == (first.connected_at, started, {"page": 3}, started, NOW, "active")
    stored = await key_of(sessionmaker, alice.id)
    assert stored is not None
    assert stored != first_key
    assert cipher.decrypt(stored) == KEY_1
    assert sorted(await queued(app)) == _connect_jobs(alice.id)


async def test_no_import_is_queued_once_the_first_import_has_finished(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], redis: Redis, alice: Account
) -> None:
    async with signed_in(app, alice) as api:
        assert (await api.put(PATH, json=_key(KEY_1))).status_code == 201
        async with sessionmaker.begin() as session:
            await session.execute(
                update(HevyConnection)
                .where(HevyConnection.user_id == alice.id)
                .values(backfill_started_at=NOW, backfill_finished_at=NOW)
            )
        await redis.flushdb()  # the import ran and is gone from Redis
        again = await api.put(PATH, json=_key(KEY_1))
    assert again.status_code == 200, again.text
    # A new key always queues the template sync again (A13): a paused one resumes.
    assert sorted(await queued(app)) == _connect_jobs(alice.id, backfill=False)


async def test_a_key_hevy_refuses_is_422_invalid_key_and_stores_nothing(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    async with signed_in(app, alice) as api:
        refused = await api.put(PATH, json=_key("not-a-key-hevy-knows"))
        assert (refused.status_code, refused.json()) == (422, {"detail": "invalid_key"})
        assert await hevy_rows(sessionmaker, alice.id) == (0, 0)
        assert await queued(app) == []
        assert await hevy_requests(fake_hevy_client) == 1  # Hevy was asked, and said 401

        assert (await api.put(PATH, json=_key(KEY_1))).status_code == 201
        before = await connection_of(sessionmaker, alice.id)
        stored = await key_of(sessionmaker, alice.id)
        refused = await api.put(PATH, json=_key("not-a-key-hevy-knows"))
    assert (refused.status_code, refused.json()) == (422, {"detail": "invalid_key"})
    after = await connection_of(sessionmaker, alice.id)
    assert before is not None
    assert after is not None
    assert (after.status, after.username, after.connected_at) == (
        before.status,
        before.username,
        before.connected_at,
    )
    assert await key_of(sessionmaker, alice.id) == stored
    assert stored is not None
    assert cipher.decrypt(stored) == KEY_1


# ---------------------------------------------------------------- one account, one user


async def test_an_account_connected_by_another_user_is_409_and_stores_nothing(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
) -> None:
    async with signed_in(app, alice) as as_alice:
        assert (await as_alice.put(PATH, json=_key(KEY_1))).status_code == 201
    alice_key = await key_of(sessionmaker, alice.id)
    async with signed_in(app, bob) as as_bob:
        taken = await as_bob.put(PATH, json=_key(KEY_1))
    assert (taken.status_code, taken.json()) == (409, {"detail": "hevy_account_taken"})
    assert await hevy_rows(sessionmaker, bob.id) == (0, 0)
    assert await hevy_rows(sessionmaker, alice.id) == (1, 1)
    assert await key_of(sessionmaker, alice.id) == alice_key
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert connection.status == "active"
    assert sorted(await queued(app)) == _connect_jobs(alice.id)


async def test_two_users_connecting_one_account_at_once_one_wins(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
) -> None:
    async with signed_in(app, alice) as as_alice, signed_in(app, bob) as as_bob:
        answers = await asyncio.gather(
            as_alice.put(PATH, json=_key(KEY_1)), as_bob.put(PATH, json=_key(KEY_1))
        )
    assert sorted(a.status_code for a in answers) == [201, 409], [a.text for a in answers]
    winner = alice if answers[0].status_code == 201 else bob
    loser = bob if winner is alice else alice
    assert await hevy_rows(sessionmaker, winner.id) == (1, 1)
    assert await hevy_rows(sessionmaker, loser.id) == (0, 0)
    assert sorted(await queued(app)) == _connect_jobs(winner.id)


async def test_one_user_connecting_twice_at_once_keeps_one_row_and_one_import(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    async with signed_in(app, alice) as api:
        answers = await asyncio.gather(
            api.put(PATH, json=_key(KEY_1)), api.put(PATH, json=_key(KEY_1))
        )
    assert sorted(a.status_code for a in answers) == [200, 201], [a.text for a in answers]
    assert await hevy_rows(sessionmaker, alice.id) == (1, 1)
    assert sorted(await queued(app)) == _connect_jobs(alice.id)


async def test_each_user_sees_only_their_own_connection(
    app: FastAPI, alice: Account, bob: Account, fake_hevy: FakeHevyState
) -> None:
    async with signed_in(app, alice) as as_alice, signed_in(app, bob) as as_bob:
        assert (await as_alice.put(PATH, json=_key(KEY_1))).status_code == 201
        missing = await as_bob.get(PATH)
        assert (missing.status_code, missing.json()) == (404, {"detail": "hevy_not_connected"})
        assert (await as_bob.put(PATH, json=_key(KEY_2))).status_code == 201
        mine = await as_alice.get(PATH)
        theirs = await as_bob.get(PATH)
    assert mine.status_code == theirs.status_code == 200
    assert set(mine.json()) == CONNECTION_FIELDS
    assert mine.json()["username"] == fake_hevy.account_number(1).username
    assert theirs.json()["username"] == fake_hevy.account_number(2).username


async def test_another_hevy_account_of_the_same_user_is_409(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    async with signed_in(app, alice) as api:
        assert (await api.put(PATH, json=_key(KEY_1))).status_code == 201
        other = await api.put(PATH, json=_key(KEY_2))
    assert (other.status_code, other.json()) == (409, {"detail": "hevy_account_differs"})
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert (connection.hevy_user_id, connection.username) == (
        fake_hevy.account_number(1).id,
        fake_hevy.account_number(1).username,
    )
    stored = await key_of(sessionmaker, alice.id)
    assert stored is not None
    assert cipher.decrypt(stored) == KEY_1


async def test_put_while_disconnecting_is_409(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    await connect_hevy(
        sessionmaker,
        cipher,
        alice.id,
        hevy_user_id=fake_hevy.account_number(1).id,
        key=KEY_1,
        status=HevyStatus.DISCONNECTING,
    )
    async with signed_in(app, alice) as api:
        refused = await api.put(PATH, json=_key(KEY_1))
    assert (refused.status_code, refused.json()) == (409, {"detail": "hevy_disconnecting"})
    assert await hevy_requests(fake_hevy_client) == 0  # refused before Hevy was asked
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert connection.status == "disconnecting"
    assert await hevy_rows(sessionmaker, alice.id) == (1, 0)
    assert await queued(app) == []


# ---------------------------------------------------------------- Hevy off or unreachable


async def test_hevy_off_answers_404_on_all_three_routes(
    integration_settings: Settings,
    hevy_client: HevyClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    assert integration_settings.hevy_enabled is False
    app = create_app(integration_settings)
    app.dependency_overrides[get_hevy_client] = lambda: hevy_client
    stored = await connect_hevy(
        sessionmaker, cipher, alice.id, hevy_user_id=fake_hevy.account_number(1).id, key=KEY_1
    )
    async with LifespanManager(app), signed_in(app, alice) as api:
        answers = [
            await api.get(PATH),
            await api.put(PATH, json=_key(KEY_1)),
            await api.delete(PATH),
        ]
        jobs = await queued(app)
    for answer in answers:
        assert (answer.status_code, answer.json()) == (404, {"detail": "Not Found"})
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert connection.status == "active"
    assert await key_of(sessionmaker, alice.id) == stored
    assert await hevy_requests(fake_hevy_client) == 0
    assert jobs == []


@pytest.mark.parametrize("cause", ["hevy down", "budget closed", "breaker open"])
async def test_hevy_unreachable_is_503_and_stores_nothing(
    cause: str,
    app: FastAPI,
    hevy_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    app.state.clock = lambda: NOW
    retry_after: str | None = None
    if cause == "hevy down":
        await _hevy_down(fake_hevy_client)
    elif cause == "budget closed":
        closed = Recorder(deny=Allowance(False, NOW + timedelta(seconds=90)))
        client = fake_backed_client(fake_hevy_client, hevy_settings, budget=closed)
        app.dependency_overrides[get_hevy_client] = lambda: client
        retry_after = "90"
    else:
        settings = hevy_settings.model_copy(update={"hevy_breaker_failure_threshold": 1})
        client = fake_backed_client(fake_hevy_client, settings, clock=lambda: NOW)
        app.dependency_overrides[get_hevy_client] = lambda: client
        await _hevy_down(fake_hevy_client)
        async with signed_in(app, alice) as api:
            assert (await api.put(PATH, json=_key(KEY_1))).status_code == 503  # opens it
        await _hevy_down(fake_hevy_client, down=False)
        retry_after = "30"  # the breaker's cooldown, HEVY_BREAKER_COOLDOWN_S
    async with signed_in(app, alice) as api:
        response = await api.put(PATH, json=_key(KEY_1))
    assert (response.status_code, response.json()) == (503, {"detail": "hevy_unavailable"})
    assert response.headers.get("retry-after") == retry_after
    assert await hevy_rows(sessionmaker, alice.id) == (0, 0)
    assert await queued(app) == []


# ---------------------------------------------------------------- the key stays inside


async def test_the_stored_key_is_encrypted(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    hevy_settings: Settings,
    alice: Account,
) -> None:
    async with signed_in(app, alice) as api:
        assert (await api.put(PATH, json=_key(KEY_1))).status_code == 201
    stored = await key_of(sessionmaker, alice.id)
    assert stored is not None
    assert KEY_1.encode() not in stored
    assert TokenCipher.from_settings(hevy_settings).decrypt(stored) == KEY_1


@dataclass(frozen=True)
class Clients:
    alice: httpx.AsyncClient
    bob: httpx.AsyncClient
    fake: httpx.AsyncClient


Sent = tuple[httpx.Response, str]


async def _created(c: Clients) -> Sent:
    return await c.alice.put(PATH, json=_key(KEY_1)), KEY_1


async def _updated(c: Clients) -> Sent:
    await c.alice.put(PATH, json=_key(KEY_1))
    return await c.alice.put(PATH, json=_key(KEY_1)), KEY_1


async def _read(c: Clients) -> Sent:
    await c.alice.put(PATH, json=_key(KEY_1))
    return await c.alice.get(PATH), KEY_1


async def _refused_by_hevy(c: Clients) -> Sent:
    return await c.alice.put(PATH, json=_key(SECRET)), SECRET


async def _blank(c: Clients) -> Sent:
    return await c.alice.put(PATH, json=_key("   ")), "   "


async def _too_long(c: Clients) -> Sent:
    sent = (SECRET * 200)[:5000]
    return await c.alice.put(PATH, json=_key(sent)), sent


async def _not_ascii(c: Clients) -> Sent:
    sent = f"{SECRET}-şifre"
    return await c.alice.put(PATH, json=_key(sent)), sent


async def _as_list(c: Clients) -> Sent:
    return await c.alice.put(PATH, json=_key([SECRET])), SECRET


async def _as_number(c: Clients) -> Sent:
    return await c.alice.put(PATH, json=_key(918273645546372819)), "918273645546372819"


async def _misspelt(c: Clients) -> Sent:
    return await c.alice.put(PATH, json={"apikey": SECRET}), SECRET


async def _as_text(c: Clients) -> Sent:
    response = await c.alice.put(PATH, content=SECRET, headers={"content-type": "text/plain"})
    return response, SECRET


async def _json_string(c: Clients) -> Sent:
    return await c.alice.put(PATH, json=SECRET), SECRET


async def _taken(c: Clients) -> Sent:
    await c.alice.put(PATH, json=_key(KEY_1))
    return await c.bob.put(PATH, json=_key(KEY_1)), KEY_1


async def _unavailable(c: Clients) -> Sent:
    await _hevy_down(c.fake)
    return await c.alice.put(PATH, json=_key(KEY_1)), KEY_1


async def _disconnected(c: Clients) -> Sent:
    await c.alice.put(PATH, json=_key(KEY_1))
    return await c.alice.delete(PATH), KEY_1


INVALID_KEY = {"detail": "invalid_key"}
INVALID_REQUEST = {"detail": "invalid_request"}
# Status, the exact body (None: a connection), how the answer is made.
ANSWERS: dict[str, tuple[int, dict[str, Any] | None, Callable[[Clients], Awaitable[Sent]]]] = {
    "201 connected": (201, None, _created),
    "200 new key": (200, None, _updated),
    "200 read": (200, None, _read),
    "422 hevy refused the key": (422, INVALID_KEY, _refused_by_hevy),
    "422 blank key": (422, INVALID_KEY, _blank),
    "422 key too long": (422, INVALID_KEY, _too_long),
    "422 key not ascii": (422, INVALID_KEY, _not_ascii),
    "422 key as a list": (422, INVALID_REQUEST, _as_list),
    "422 key as a number": (422, INVALID_REQUEST, _as_number),
    "422 misspelt field": (422, INVALID_REQUEST, _misspelt),
    "422 body as text": (422, INVALID_REQUEST, _as_text),
    "422 body a json string": (422, INVALID_REQUEST, _json_string),
    "409 account taken": (409, {"detail": "hevy_account_taken"}, _taken),
    "503 hevy down": (503, {"detail": "hevy_unavailable"}, _unavailable),
    "202 disconnecting": (
        202,
        {"status": "disconnecting", "deleted_at_hevy": False},
        _disconnected,
    ),
}


@pytest.mark.parametrize("case", ANSWERS)
async def test_no_answer_holds_the_key(
    case: str,
    app: FastAPI,
    alice: Account,
    bob: Account,
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    status, body, answer = ANSWERS[case]
    async with signed_in(app, alice) as as_alice, signed_in(app, bob) as as_bob:
        response, sent = await answer(Clients(as_alice, as_bob, fake_hevy_client))
    assert response.status_code == status, response.text
    if body is None:
        assert set(response.json()) == CONNECTION_FIELDS
    else:
        assert response.json() == body
    assert sent not in response.text
    for name, value in response.headers.items():
        assert sent not in value, name


def _leaves(value: object) -> Iterator[str]:
    """Every value of a log entry as text, at any depth."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _leaves(item)
    elif isinstance(value, list | tuple | set):
        for item in value:
            yield from _leaves(item)
    elif isinstance(value, bytes):
        yield value.decode("latin-1")
    else:
        yield str(value)


def _line(entries: list[dict[str, Any]], event: str, **fields: object) -> dict[str, Any]:
    found = [e for e in entries if e["event"] == event and fields.items() <= e.items()]
    assert len(found) == 1, (event, fields, [e for e in entries if e["event"] == event])
    return found[0]


async def test_no_log_line_holds_the_key(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    access = HevyAccess(sessionmaker, cipher, hevy_client, enabled=True)
    ctx = job_ctx(sessionmaker, cipher, hevy_client, f"hevy-disconnect:{alice.id}", access=access)
    with structlog.testing.capture_logs() as entries:
        async with signed_in(app, alice) as as_alice, signed_in(app, bob) as as_bob:
            assert (await as_alice.put(PATH, json=_key(KEY_1))).status_code == 201
            stored = await key_of(sessionmaker, alice.id)
            assert (await as_alice.put(PATH, json=_key(SECRET))).status_code == 422
            assert (await as_bob.put(PATH, json=_key(KEY_1))).status_code == 409
            await _hevy_down(fake_hevy_client)
            assert (await as_bob.put(PATH, json=_key(KEY_2))).status_code == 503
            await _hevy_down(fake_hevy_client, down=False)
            rotated = await fake_hevy_client.post("/_control/keys/rotate", json={"account": 1})
            with pytest.raises(HevyPausedError):
                await access.call(alice.id, lambda hevy, key: hevy.user_info(key))
            assert (await as_alice.delete(PATH)).status_code == 202
        assert await hevy_disconnect(ctx, alice.id) == "removed"

    assert stored is not None
    secrets = [KEY_1, KEY_2, SECRET, rotated.json()["key"], stored.decode()]
    for entry in entries:
        for text in _leaves(entry):
            assert not any(secret in text for secret in secrets), entry

    def at(level: str, event: str, **fields: object) -> None:
        assert _line(entries, event, **fields)["log_level"] == level

    at(
        "info",
        "hevy_connected",
        user_id=alice.id,
        created=True,
        backfill_enqueued=True,
        templates_enqueued=True,
        body_enqueued=True,
    )
    at("info", "hevy_connect_refused", user_id=alice.id, status=422, outcome="invalid_key")
    at("info", "hevy_connect_refused", user_id=bob.id, status=409, outcome="hevy_account_taken")
    # Hevy's own failure is the `hevy_call` warning of the client; this line only says what
    # the route answered (A17).
    at("info", "hevy_connect_failed", user_id=bob.id, status=503, error="HevyUnavailable")
    at("warning", "hevy_key_rejected", user_id=alice.id)
    at("info", "hevy_disconnect_requested", user_id=alice.id, disconnect_enqueued=True)
    at("info", "hevy_disconnected", user_id=alice.id, removed=True)
