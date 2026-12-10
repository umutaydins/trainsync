"""P9.12, ADR 0040 "Leaving": `DELETE /v1/me/hevy` ends access at once, `hevy_disconnect` removes
the connection, and nothing of another user is touched."""

from typing import Any

import structlog
from arq.worker import Worker
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_hevy.state import FakeHevyState
from tests.support.accounts import Account, create_user, signed_in
from tests.support.hevy_connections import (
    KEY_1,
    KEY_2,
    connect_hevy,
    connection_of,
    hevy_rows,
    queued,
)
from tests.support.hevy_links import (
    builtin_id,
    exercises_of,
    job_ctx,
    link_template,
    links_of,
    own_exercise,
)
from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import redis_settings
from trainsync.core.settings import Settings
from trainsync.entrypoints.worker.settings import WorkerSettings
from trainsync.integrations.hevy.client import HevyClient
from trainsync.modules.hevy.models import HevyStatus, LinkOrigin
from trainsync.modules.hevy.tasks import hevy_disconnect

PATH = "/v1/me/hevy"
DISCONNECTING = {"status": "disconnecting", "deleted_at_hevy": False}


def _ctx(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy: HevyClient,
    user_id: int,
    *,
    enabled: bool = True,
) -> dict[str, Any]:
    return job_ctx(sessionmaker, cipher, hevy, f"hevy-disconnect:{user_id}", enabled=enabled)


async def _run_worker(settings: Settings) -> None:
    """A burst worker as production builds it: the registered functions and `startup`."""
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


async def test_delete_marks_disconnecting_and_drops_the_key_at_once(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await connect_hevy(
        sessionmaker, cipher, alice.id, hevy_user_id=fake_hevy.account_number(1).id, key=KEY_1
    )
    async with signed_in(app, alice) as api:
        response = await api.delete(PATH)
        seen = await api.get(PATH)
    assert (response.status_code, response.json()) == (202, DISCONNECTING)
    assert (seen.status_code, seen.json()["status"]) == (200, "disconnecting")
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert connection.status == "disconnecting"
    assert await hevy_rows(sessionmaker, alice.id) == (1, 0)  # no key, before any job ran
    assert await queued(app) == [("hevy_disconnect", (alice.id,), f"hevy-disconnect:{alice.id}")]


async def test_the_job_removes_only_this_user_s_connection(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
) -> None:
    carol = await create_user(sessionmaker, "carol@example.com")
    # fake_hevy seeds two accounts; carol's is only a row here, the job calls nothing.
    accounts = [fake_hevy.account_number(1).id, fake_hevy.account_number(2).id, "hevy-of-carol"]
    await connect_hevy(sessionmaker, cipher, alice.id, hevy_user_id=accounts[0], key=KEY_1)
    await connect_hevy(
        sessionmaker,
        cipher,
        bob.id,
        hevy_user_id=accounts[1],
        key=KEY_2,
        status=HevyStatus.DISCONNECTING,
    )
    await connect_hevy(sessionmaker, cipher, carol.id, hevy_user_id=accounts[2], key="k3")
    # Each has a link to a built-in and one to an exercise the template sync made (P9.13).
    bench = await builtin_id(sessionmaker, "bench-press")
    made = {}
    for user in (alice, bob, carol):
        made[user.id] = await own_exercise(sessionmaker, user.id, f"hevy-own-{user.id}", "Made")
        await link_template(
            sessionmaker, user.id, "79D0BB3A", origin=LinkOrigin.BUILTIN, exercise_id=bench
        )
        await link_template(
            sessionmaker,
            user.id,
            f"own-{user.id}",
            origin=LinkOrigin.CREATED,
            exercise_id=made[user.id],
        )
    others = {user.id: await links_of(sessionmaker, user.id) for user in (bob, carol)}
    async with signed_in(app, alice) as api:
        assert (await api.delete(PATH)).status_code == 202

    ctx = _ctx(sessionmaker, cipher, hevy_client, alice.id)
    assert await hevy_disconnect(ctx, alice.id) == "removed"

    assert await hevy_rows(sessionmaker, alice.id) == (0, 0)
    assert await hevy_rows(sessionmaker, bob.id) == (1, 0)  # its own job will remove it
    assert await hevy_rows(sessionmaker, carol.id) == (1, 1)
    # The links go with the connection; the exercise the sync made stays the user's (A7).
    assert await links_of(sessionmaker, alice.id) == {}
    assert [e["id"] for e in await exercises_of(sessionmaker, alice.id)] == [made[alice.id]]
    assert {user.id: await links_of(sessionmaker, user.id) for user in (bob, carol)} == others
    others = await connection_of(sessionmaker, carol.id)
    assert others is not None
    assert others.status == "active"


async def test_the_job_twice_changes_nothing_and_does_not_fail(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
) -> None:
    for user, number in ((alice, 1), (bob, 2)):
        await connect_hevy(
            sessionmaker,
            cipher,
            user.id,
            hevy_user_id=fake_hevy.account_number(number).id,
            key=f"key-{number}",
            status=HevyStatus.DISCONNECTING,
        )
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice.id)
    assert await hevy_disconnect(ctx, alice.id) == "removed"
    assert await hevy_disconnect(ctx, alice.id) == "nothing_to_do"
    assert await hevy_rows(sessionmaker, alice.id) == (0, 0)
    assert await hevy_rows(sessionmaker, bob.id) == (1, 0)


async def test_the_job_leaves_a_connection_that_is_not_disconnecting(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """A late or repeated job after the user connected again removes nothing."""
    await connect_hevy(
        sessionmaker, cipher, alice.id, hevy_user_id=fake_hevy.account_number(1).id, key=KEY_1
    )
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice.id)
    assert await hevy_disconnect(ctx, alice.id) == "nothing_to_do"
    assert await hevy_rows(sessionmaker, alice.id) == (1, 1)


async def test_a_second_delete_answers_202_again_with_one_job(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await connect_hevy(
        sessionmaker, cipher, alice.id, hevy_user_id=fake_hevy.account_number(1).id, key=KEY_1
    )
    async with signed_in(app, alice) as api:
        first = await api.delete(PATH)
        second = await api.delete(PATH)
    assert (first.status_code, first.json()) == (202, DISCONNECTING)
    assert (second.status_code, second.json()) == (202, DISCONNECTING)
    assert await queued(app) == [("hevy_disconnect", (alice.id,), f"hevy-disconnect:{alice.id}")]


async def test_delete_without_a_connection_is_404(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await connect_hevy(
        sessionmaker, cipher, bob.id, hevy_user_id=fake_hevy.account_number(2).id, key=KEY_2
    )
    async with signed_in(app, alice) as api:
        missing = await api.delete(PATH)
        assert (missing.status_code, missing.json()) == (404, {"detail": "hevy_not_connected"})
        assert await queued(app) == []

        assert (await api.put(PATH, json={"api_key": KEY_1})).status_code == 201
        assert (await api.delete(PATH)).status_code == 202
        await hevy_disconnect(_ctx(sessionmaker, cipher, hevy_client, alice.id), alice.id)
        gone = [await api.get(PATH), await api.delete(PATH)]
        for answer in gone:
            assert (answer.status_code, answer.json()) == (404, {"detail": "hevy_not_connected"})
        again = await api.put(PATH, json={"api_key": KEY_1})  # connecting again is a new start
    assert again.status_code == 201, again.text
    assert await hevy_rows(sessionmaker, bob.id) == (1, 1)


async def test_the_worker_runs_the_queued_disconnect(
    app: FastAPI,
    hevy_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await connect_hevy(
        sessionmaker, cipher, alice.id, hevy_user_id=fake_hevy.account_number(1).id, key=KEY_1
    )
    async with signed_in(app, alice) as api:
        assert (await api.delete(PATH)).status_code == 202
    await _run_worker(hevy_settings)  # Hevy's address is `.invalid`: the job calls nothing
    assert await hevy_rows(sessionmaker, alice.id) == (0, 0)
    assert await queued(app) == []


async def test_a_second_disconnect_soon_after_the_first_is_queued(
    app: FastAPI,
    hevy_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
) -> None:
    """`hevy_disconnect` keeps no result (A10): arq would refuse the same job id for an hour."""
    async with signed_in(app, alice) as api:
        assert (await api.put(PATH, json={"api_key": KEY_1})).status_code == 201
        assert (await api.delete(PATH)).status_code == 202
        await _run_worker(hevy_settings)
        assert await hevy_rows(sessionmaker, alice.id) == (0, 0)
        assert (await api.put(PATH, json={"api_key": KEY_1})).status_code == 201
        assert (await api.delete(PATH)).status_code == 202
    disconnects = [job for job in await queued(app) if job[0] == "hevy_disconnect"]
    assert disconnects == [("hevy_disconnect", (alice.id,), f"hevy-disconnect:{alice.id}")]


async def test_the_job_s_log_lines_carry_job_id_and_user_id(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await connect_hevy(
        sessionmaker,
        cipher,
        alice.id,
        hevy_user_id=fake_hevy.account_number(1).id,
        key=KEY_1,
        status=HevyStatus.DISCONNECTING,
    )
    captured = structlog.testing.LogCapture()
    old = structlog.get_config()
    structlog.configure(processors=[structlog.contextvars.merge_contextvars, captured])
    try:
        await hevy_disconnect(_ctx(sessionmaker, cipher, hevy_client, alice.id), alice.id)
    finally:
        structlog.configure(**old)
    (line,) = [e for e in captured.entries if e["event"] == "hevy_disconnected"]
    assert line["job_id"] == f"hevy-disconnect:{alice.id}"
    assert line["job_name"] == "hevy_disconnect"
    assert line["user_id"] == alice.id
    assert line["removed"] is True


async def test_the_job_runs_while_hevy_is_off(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    """It calls nothing at Hevy and ends a removal the user asked for (A6)."""
    await connect_hevy(
        sessionmaker,
        cipher,
        alice.id,
        hevy_user_id=fake_hevy.account_number(1).id,
        key=KEY_1,
        status=HevyStatus.DISCONNECTING,
    )
    ctx = _ctx(sessionmaker, cipher, hevy_client, alice.id, enabled=False)
    assert await hevy_disconnect(ctx, alice.id) == "removed"
    assert await hevy_rows(sessionmaker, alice.id) == (0, 0)
