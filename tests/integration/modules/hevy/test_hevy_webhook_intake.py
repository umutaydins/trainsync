"""P9.15, ADR 0040 "Webhook": `POST /webhooks/hevy` only validates, persists and enqueues. The
secret names the user; a delivery is stored once per user and workout and answered `200` before
any worker runs, with no call to Hevy; every refused secret gets one and the same `401`, checked
before the body is read; a body that is not a workout id is `400`; Hevy off is `404`; and the
secret is in no log line, no later answer and the database only as its SHA-256."""

import base64
import hashlib
import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import respx
import structlog
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, signed_in
from tests.support.hevy_connections import KEY_1, connect_hevy, hevy_requests, queued
from tests.support.hevy_webhooks import (
    BODY,
    INVALID,
    REFUSED,
    SECRET_PATH,
    WORKOUT_ID,
    dedup_key,
    deliver,
    intake_count,
    new_secret,
    store_secret,
    token_of,
    webhook_events,
)
from trainsync.core import deps
from trainsync.core.crypto import TokenCipher
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app

PATH = "/v1/me/hevy"
# Plainly not a secret of anyone: the shape of one, for a secret nobody was given.
UNKNOWN_TOKEN = "fake-webhook-secret-nobody-was-given-000000"


async def _connected(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    account: Account,
) -> str:
    """A connection of the account and a secret made through the API: the header value."""
    await connect_hevy(
        sessionmaker, cipher, account.id, hevy_user_id=f"hevy-{account.id}", key=KEY_1
    )
    async with signed_in(app, account) as api:
        return await new_secret(api)


def _job(event_id: int) -> tuple[str, tuple[object, ...], str]:
    return ("process_webhook_event", (event_id,), f"webhook:{event_id}")


# ---------------------------------------------------------------- stored once, answered at once


async def test_a_delivery_is_stored_once_queued_and_answered_200(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    authorization = await _connected(app, sessionmaker, cipher, alice)
    queued_before, duplicate_before = intake_count("queued"), intake_count("duplicate")
    first = await deliver(app, authorization, BODY)
    again = await deliver(app, authorization, BODY)
    assert (first.status_code, first.json()) == (200, {"status": "queued"})
    assert (again.status_code, again.json()) == (200, {"status": "duplicate"})
    (event,) = await webhook_events(sessionmaker)
    assert event.source == "hevy"
    assert event.payload == {"user_id": alice.id, "workout_id": WORKOUT_ID}
    assert event.dedup_key == dedup_key(alice.id, WORKOUT_ID)
    # Answered before any worker ran: the event waits, its job is queued.
    assert (event.status, event.attempts, event.processed_at) == ("pending", 0, None)
    assert await queued(app) == [_job(event.id)]
    assert intake_count("queued") - queued_before == 1
    assert intake_count("duplicate") - duplicate_before == 1


async def test_the_handler_makes_no_outbound_call(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    authorization = await _connected(app, sessionmaker, cipher, alice)
    # No routes: any request that leaves the process fails with "not mocked"; the app's Hevy
    # client talks to the in-process fake_hevy, which counts what it answers.
    with respx.mock(assert_all_mocked=True) as router:
        for n in range(3):
            response = await deliver(app, authorization, {"workoutId": f"workout-{n}"})
            assert response.status_code == 200
    assert router.calls.call_count == 0
    assert await hevy_requests(fake_hevy_client) == 0
    events = await webhook_events(sessionmaker)
    assert [(e.status, e.attempts) for e in events] == [("pending", 0)] * 3


async def test_two_users_one_workout_id_are_two_events(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    alices = await _connected(app, sessionmaker, cipher, alice)
    bobs = await _connected(app, sessionmaker, cipher, bob)
    assert (await deliver(app, alices, BODY)).json() == {"status": "queued"}
    assert (await deliver(app, bobs, BODY)).json() == {"status": "queued"}
    events = await webhook_events(sessionmaker)
    assert [(e.payload, e.dedup_key) for e in events] == [
        ({"user_id": alice.id, "workout_id": WORKOUT_ID}, dedup_key(alice.id, WORKOUT_ID)),
        ({"user_id": bob.id, "workout_id": WORKOUT_ID}, dedup_key(bob.id, WORKOUT_ID)),
    ]
    assert sorted(await queued(app)) == sorted(_job(e.id) for e in events)


async def test_a_rotated_secret_s_old_value_is_401_and_the_new_one_is_200(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    first = await _connected(app, sessionmaker, cipher, alice)
    async with signed_in(app, alice) as api:
        second = await new_secret(api)
    assert second != first
    old = await deliver(app, first, BODY)
    assert (old.status_code, old.content) == (401, REFUSED)
    new = await deliver(app, second, BODY)
    assert (new.status_code, new.json()) == (200, {"status": "queued"})
    (event,) = await webhook_events(sessionmaker)
    assert event.payload["user_id"] == alice.id


# ---------------------------------------------------------------- refused secrets


REFUSED_CASES = ["no_header", "empty", "bearer_only", "basic_scheme", "unknown", "removed"]


@pytest.mark.parametrize("case", REFUSED_CASES)
async def test_a_refused_secret_is_401_and_writes_nothing(
    case: str,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    authorization = await _connected(app, sessionmaker, cipher, alice)
    token = token_of(authorization)
    if case == "removed":
        async with signed_in(app, alice) as api:
            assert (await api.delete(SECRET_PATH)).status_code == 204
    presented = {
        "no_header": None,
        "empty": "",
        "bearer_only": "Bearer",
        "basic_scheme": f"Basic {token}",  # the real secret, under another scheme
        "unknown": f"Bearer {UNKNOWN_TOKEN}",
        "removed": authorization,
    }[case]
    refused_before = intake_count("refused")
    with structlog.testing.capture_logs() as entries:
        response = await deliver(app, presented, BODY)
    assert response.status_code == 401
    assert response.content == REFUSED
    assert response.headers["www-authenticate"] == "Bearer"
    assert await webhook_events(sessionmaker) == []
    assert await queued(app) == []
    assert intake_count("refused") - refused_before == 1
    reason = "unknown_secret" if case in ("unknown", "removed") else "no_secret"
    (line,) = [e for e in entries if e["event"] == "hevy_webhook_refused"]
    assert line == {
        "event": "hevy_webhook_refused",
        "log_level": "warning",
        "reason": reason,
        "status": 401,
    }


async def test_the_secret_is_checked_before_the_body(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    await _connected(app, sessionmaker, cipher, alice)
    for presented in (None, f"Bearer {UNKNOWN_TOKEN}"):
        for content in (b"not json", b'{"workoutId": ""}', json.dumps(BODY).encode() * 40):
            response = await deliver(app, presented, content=content)
            assert (response.status_code, response.content) == (401, REFUSED), content
    assert await webhook_events(sessionmaker) == []


# ---------------------------------------------------------------- refused bodies


def _padded(size: int) -> bytes:
    """A valid body of exactly `size` bytes: the workout id and a key Hevy might add."""
    base = json.dumps({"workoutId": WORKOUT_ID, "padding": ""}).encode()
    return json.dumps({"workoutId": WORKOUT_ID, "padding": "x" * (size - len(base))}).encode()


BAD_BODIES = {
    "not_json": b"workoutId=aaaaaaaa",
    "not_an_object": json.dumps([WORKOUT_ID]).encode(),
    "empty_body": b"",
    "empty_object": b"{}",
    "number": b'{"workoutId": 12345}',
    "empty_string": b'{"workoutId": ""}',
    "too_long": json.dumps({"workoutId": "w" * 65}).encode(),
    "not_visible": b'{"workoutId": "aaaaaaaa bbbb"}',
    "over_1_kib": _padded(1025),
}


@pytest.mark.parametrize("case", BAD_BODIES)
async def test_a_body_that_is_not_a_workout_id_is_400(
    case: str,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    authorization = await _connected(app, sessionmaker, cipher, alice)
    invalid_before = intake_count("invalid")
    with structlog.testing.capture_logs() as entries:
        response = await deliver(app, authorization, content=BAD_BODIES[case])
    assert (response.status_code, response.content) == (400, INVALID)
    assert await webhook_events(sessionmaker) == []
    assert await queued(app) == []
    assert intake_count("invalid") - invalid_before == 1
    (line,) = [e for e in entries if e["event"] == "hevy_webhook_invalid"]
    assert line == {
        "event": "hevy_webhook_invalid",
        "log_level": "info",
        "user_id": alice.id,
        "status": 400,
    }


async def test_a_body_at_its_bounds_is_taken(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    authorization = await _connected(app, sessionmaker, cipher, alice)
    longest_id = "w" * 64
    assert len(_padded(1024)) == 1024
    for content in (json.dumps({"workoutId": longest_id}).encode(), _padded(1024)):
        response = await deliver(app, authorization, content=content)
        assert (response.status_code, response.json()) == (200, {"status": "queued"}), content
    events = await webhook_events(sessionmaker)
    assert [e.payload["workout_id"] for e in events] == [longest_id, WORKOUT_ID]


# ---------------------------------------------------------------- Hevy off, Redis down


async def test_hevy_off_is_404_and_stores_nothing(
    integration_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    assert integration_settings.hevy_enabled is False
    await connect_hevy(sessionmaker, cipher, alice.id, hevy_user_id="hevy-alice", key=KEY_1)
    await store_secret(sessionmaker, alice.id, UNKNOWN_TOKEN)
    off = create_app(integration_settings)
    async with LifespanManager(off):
        response = await deliver(off, f"Bearer {UNKNOWN_TOKEN}", BODY)
    assert (response.status_code, response.json()) == (404, {"detail": "Not Found"})
    assert await webhook_events(sessionmaker) == []


async def test_an_enqueue_failure_still_answers_200_and_keeps_the_event(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    authorization = await _connected(app, sessionmaker, cipher, alice)

    class BrokenQueue:
        async def enqueue_webhook_event(self, event_id: int) -> bool:
            raise ConnectionError("redis down")

    app.dependency_overrides[deps.get_job_queue] = BrokenQueue
    with structlog.testing.capture_logs() as entries:
        response = await deliver(app, authorization, BODY)
    # Stored but not queued: the retry cron sweeps a stale `pending` event (ADR 0008).
    assert (response.status_code, response.json()) == (200, {"status": "queued"})
    (event,) = await webhook_events(sessionmaker)
    assert event.status == "pending"
    (line,) = [e for e in entries if e["event"] == "hevy_webhook_enqueue_failed"]
    assert (line["log_level"], line["event_id"]) == ("error", event.id)


# ---------------------------------------------------------------- the secret stays secret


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


def _forms(token: str) -> list[str]:
    """The secret and every form of its hash a careless line could hold."""
    digest = hashlib.sha256(token.encode()).digest()
    return [token, digest.hex(), base64.b64encode(digest).decode(), digest.decode("latin-1")]


def _line(entries: list[dict[str, Any]], event: str, **fields: object) -> dict[str, Any]:
    found = [e for e in entries if e["event"] == event and fields.items() <= e.items()]
    assert len(found) == 1, (event, fields, [e for e in entries if e["event"] == event])
    return found[0]


async def test_the_secret_is_never_logged_answered_again_or_stored_in_clear(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    await connect_hevy(sessionmaker, cipher, alice.id, hevy_user_id="hevy-alice", key=KEY_1)
    with structlog.testing.capture_logs() as entries:
        async with signed_in(app, alice) as api:
            first = await new_secret(api)
            later = [await api.get(PATH)]
            later.append(await deliver(app, first, BODY))
            later.append(await deliver(app, f"Basic {token_of(first)}", BODY))
            later.append(await deliver(app, first, content=b"not json"))
            second = await new_secret(api)
            later.append(await deliver(app, first, BODY))
            later.append(await api.get(PATH))
            async with sessionmaker() as session:
                stored = [
                    str(row)
                    for table in ("hevy_api_keys", "hevy_connections", "webhook_events")
                    for row in (
                        await session.execute(text(f"SELECT row_to_json(t) FROM {table} t"))  # noqa: S608
                    ).scalars()
                ]
            later.append(await api.delete(SECRET_PATH))
            later.append(await api.get(PATH))
    assert [r.status_code for r in later] == [200, 200, 401, 400, 401, 200, 204, 200]

    handed_out = [token_of(first), token_of(second)]
    forms = [form for token in handed_out for form in _forms(token)]
    for entry in entries:
        for leaf in _leaves(entry):
            assert not any(form in leaf for form in forms), entry
    for response in later:
        for token in handed_out:
            assert token not in response.text
            assert all(token not in value for value in response.headers.values())
    # A `bytea` column is text as hex in `row_to_json`: the secret's bytes would show that way.
    in_clear = handed_out + [token.encode().hex() for token in handed_out]
    for row in stored:
        assert not any(form in row for form in in_clear), row

    def at(level: str, event: str, **fields: object) -> None:
        assert _line(entries, event, **fields)["log_level"] == level

    at("info", "hevy_webhook_secret_created", user_id=alice.id, rotated=False)
    at("info", "hevy_webhook_secret_created", user_id=alice.id, rotated=True)
    (event,) = await webhook_events(sessionmaker)
    at("info", "hevy_webhook_received", user_id=alice.id, event_id=event.id)
    at("warning", "hevy_webhook_refused", reason="no_secret", status=401)
    at("warning", "hevy_webhook_refused", reason="unknown_secret", status=401)
    at("info", "hevy_webhook_invalid", user_id=alice.id, status=400)
    at("info", "hevy_webhook_secret_removed", user_id=alice.id, removed=True)
