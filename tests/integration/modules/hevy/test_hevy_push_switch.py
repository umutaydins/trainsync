"""P9.17 spec items 1 and 7, plan 1.2: `PATCH /v1/me/hevy` `{push_routines}` switches the routine
push and queues it by name; `GET /v1/me/hevy` reports the switch and the routine counts. The push
job itself is tested in `test_hevy_routine_push.py`; here the switch, its refusals, the counts and
the push a new key queues while it is on (A14), for two users."""

from datetime import UTC, datetime

import pytest
import structlog
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_hevy.state import FakeHevyState
from tests.support.accounts import Account, signed_in
from tests.support.hevy_connections import KEY_1, KEY_2, connect_hevy, connection_of, queued
from trainsync.core.crypto import TokenCipher
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.integrations.hevy.client import HevyClient
from trainsync.modules.hevy.dependencies import get_hevy_client
from trainsync.modules.hevy.models import HevyConnection, HevyRoutine, HevyStatus
from trainsync.modules.training.models import Program, ProgramDay, ProgramExercise
from trainsync.modules.training.repository import ProgramRepository

PATH = "/v1/me/hevy"
EARLY = datetime(2026, 12, 9, 18, 20, tzinfo=UTC)
LATE = datetime(2026, 12, 10, 7, 5, tzinfo=UTC)
LATEST = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


async def _connect(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    account: Account,
    number: int,
    status: HevyStatus = HevyStatus.ACTIVE,
) -> None:
    key = KEY_1 if number == 1 else KEY_2
    hevy_user_id = fake_hevy.account_number(number).id
    await connect_hevy(
        sessionmaker, cipher, account.id, hevy_user_id=hevy_user_id, key=key, status=status
    )


async def _days(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, count: int
) -> list[int]:
    async with sessionmaker.begin() as session:
        program = Program(name="Upper/Lower", goal="strength", days_per_week=count, weeks=8)
        days: list[tuple[ProgramDay, list[ProgramExercise]]] = [
            (ProgramDay(day_index=i, name=f"Day {i + 1}"), []) for i in range(count)
        ]
        await ProgramRepository(session, user_id).add(program, days)
        return [day.id for day, _ in days]


async def _rows(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    created: int,
    rows: list[HevyRoutine],
) -> None:
    async with sessionmaker.begin() as session:
        session.add_all(rows)
        await session.execute(
            update(HevyConnection)
            .where(HevyConnection.user_id == user_id)
            .values(routines_created=created)
        )


async def _routine_rows(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> int:
    async with sessionmaker() as session:
        found = await session.scalar(
            select(func.count()).select_from(HevyRoutine).where(HevyRoutine.user_id == user_id)
        )
        return found or 0


def _row(user_id: int, day_id: int, routine_id: str | None, **values: object) -> HevyRoutine:
    return HevyRoutine(
        user_id=user_id,
        program_day_id=day_id,
        hevy_routine_id=routine_id,
        hevy_folder_id=None if routine_id is None else 77,
        program_version=1,
        **values,
    )


async def test_switching_on_and_off(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    alice: Account,
    bob: Account,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    await _connect(sessionmaker, cipher, fake_hevy, bob, 2)
    (day,) = await _days(sessionmaker, alice.id, 1)
    await _rows(sessionmaker, alice.id, 1, [_row(alice.id, day, "r-a1", pushed_at=EARLY)])

    with structlog.testing.capture_logs() as logs:
        async with signed_in(app, alice) as api:
            on = await api.patch(PATH, json={"push_routines": True})
            assert on.status_code == 200, on.text
            jobs_after_on = await queued(app)
            off = await api.patch(PATH, json={"push_routines": False})
            assert off.status_code == 200, off.text
            jobs_after_off = await queued(app)

    assert on.json()["push_routines"] is True
    assert off.json()["push_routines"] is False
    push = ("hevy_push_routines", (alice.id,), f"hevy-push:{alice.id}")
    assert jobs_after_on == [push]
    assert jobs_after_off == [push]  # `false` queues nothing
    assert await _routine_rows(sessionmaker, alice.id) == 1  # and keeps the mapping
    assert off.json()["routines"]["managed"] == 1
    alices = await connection_of(sessionmaker, alice.id)
    bobs = await connection_of(sessionmaker, bob.id)
    assert alices is not None
    assert bobs is not None
    assert (alices.push_routines, bobs.push_routines) == (False, False)
    lines = [line for line in logs if line["event"] == "hevy_push_routines_set"]
    seen = [(line["log_level"], line["push_routines"], line["push_enqueued"]) for line in lines]
    assert seen == [("info", True, True), ("info", False, False)]
    assert {line["user_id"] for line in lines} == {alice.id}


async def test_switching_on_leaves_the_other_user_alone(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    alice: Account,
    bob: Account,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    await _connect(sessionmaker, cipher, fake_hevy, bob, 2)
    async with signed_in(app, bob) as api:
        on = await api.patch(PATH, json={"push_routines": True})
    assert on.status_code == 200, on.text
    alices = await connection_of(sessionmaker, alice.id)
    bobs = await connection_of(sessionmaker, bob.id)
    assert alices is not None
    assert bobs is not None
    assert (alices.push_routines, bobs.push_routines) == (False, True)
    assert await queued(app) == [("hevy_push_routines", (bob.id,), f"hevy-push:{bob.id}")]


@pytest.mark.parametrize(
    "body",
    [None, {}, {"push_routines": "maybe"}, {"push_routines": "true"}, {"push_routines": 1}],
    ids=["no body", "missing", "maybe", "a text", "a number"],
)
async def test_a_body_that_is_not_a_boolean_is_422(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    alice: Account,
    body: object,
) -> None:
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    async with signed_in(app, alice) as api:
        refused = await (api.patch(PATH) if body is None else api.patch(PATH, json=body))
    assert refused.status_code == 422, refused.text
    assert refused.json() == {"detail": "invalid_request"}
    assert "maybe" not in refused.text
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert connection.push_routines is False
    assert await queued(app) == []


async def test_refusals(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    alice: Account,
    bob: Account,
) -> None:
    """Without a connection `404 hevy_not_connected`, while it is being removed `409`; the other
    user's switch never moves."""
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1, HevyStatus.DISCONNECTING)
    with structlog.testing.capture_logs() as logs:
        async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
            disconnecting = await mine.patch(PATH, json={"push_routines": True})
            not_connected = await theirs.patch(PATH, json={"push_routines": True})

    assert disconnecting.status_code == 409, disconnecting.text
    assert disconnecting.json() == {"detail": "hevy_disconnecting"}
    assert not_connected.status_code == 404, not_connected.text
    assert not_connected.json() == {"detail": "hevy_not_connected"}
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert connection.push_routines is False
    assert await connection_of(sessionmaker, bob.id) is None
    assert await queued(app) == []
    refused = [
        (line["log_level"], line["user_id"], line["status"], line["outcome"])
        for line in logs
        if line["event"] == "hevy_push_routines_refused"
    ]
    assert refused == [
        ("info", alice.id, 409, "hevy_disconnecting"),
        ("info", bob.id, 404, "hevy_not_connected"),
    ]


async def test_hevy_off_answers_404(
    integration_settings: Settings,
    hevy_client: HevyClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    alice: Account,
) -> None:
    assert integration_settings.hevy_enabled is False
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    app = create_app(integration_settings)
    app.dependency_overrides[get_hevy_client] = lambda: hevy_client
    async with LifespanManager(app), signed_in(app, alice) as api:
        answer = await api.patch(PATH, json={"push_routines": True})
        jobs = await queued(app)
    assert (answer.status_code, answer.json()) == (404, {"detail": "Not Found"})
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert connection.push_routines is False
    assert jobs == []


async def test_the_counts(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    alice: Account,
    bob: Account,
) -> None:
    """`managed` rows with a routine, `unmanaged` the routines made less those, `errors` rows
    with an error, `pushed_at` the latest write; each user's own."""
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1)
    await _connect(sessionmaker, cipher, fake_hevy, bob, 2)
    one, two, three = await _days(sessionmaker, alice.id, 3)
    (bobs_day,) = await _days(sessionmaker, bob.id, 1)
    await _rows(
        sessionmaker,
        alice.id,
        5,
        [
            _row(alice.id, one, "r-a1", pushed_at=EARLY),
            _row(alice.id, two, "r-a2", pushed_at=LATE, last_error="template_failed:5"),
            _row(alice.id, three, None),
        ],
    )
    await _rows(sessionmaker, bob.id, 1, [_row(bob.id, bobs_day, "r-b1", pushed_at=LATEST)])

    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        alices = await mine.get(PATH)
        bobs = await theirs.get(PATH)

    assert alices.status_code == 200, alices.text
    assert bobs.status_code == 200, bobs.text
    assert alices.json()["routines"] == {
        "managed": 2,
        "unmanaged": 3,
        "errors": 1,
        "pushed_at": LATE.isoformat().replace("+00:00", "Z"),
    }
    assert bobs.json()["routines"] == {
        "managed": 1,
        "unmanaged": 0,
        "errors": 0,
        "pushed_at": LATEST.isoformat().replace("+00:00", "Z"),
    }
    assert alices.json()["push_routines"] is False


async def test_a_new_key_queues_the_push_while_it_is_on(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    alice: Account,
    bob: Account,
) -> None:
    """A14 (plan part 3): `PUT /v1/me/hevy` queues the push while it is on, so a push that paused
    on a refused key resumes with the new one; with the push off (bob's) it queues none."""
    await _connect(sessionmaker, cipher, fake_hevy, alice, 1, HevyStatus.INVALID)
    await _connect(sessionmaker, cipher, fake_hevy, bob, 2)
    async with sessionmaker.begin() as session:
        await session.execute(
            update(HevyConnection)
            .where(HevyConnection.user_id == alice.id)
            .values(push_routines=True)
        )

    with structlog.testing.capture_logs() as logs:
        async with signed_in(app, alice) as api:
            saved = await api.put(PATH, json={"api_key": KEY_1})
            assert saved.status_code == 200, saved.text
        alices = await queued(app)
        async with signed_in(app, bob) as api:
            saved = await api.put(PATH, json={"api_key": KEY_2})
            assert saved.status_code == 200, saved.text
        both = await queued(app)

    push = ("hevy_push_routines", (alice.id,), f"hevy-push:{alice.id}")
    assert push in alices
    assert [job for job in both if job[0] == "hevy_push_routines"] == [push]
    lines = [line for line in logs if line["event"] == "hevy_push_queued"]
    assert lines == [
        {
            "event": "hevy_push_queued",
            "log_level": "info",
            "user_id": alice.id,
            "path": "connect",
            "push_enqueued": True,
        }
    ]
