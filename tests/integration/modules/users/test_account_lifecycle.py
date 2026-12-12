"""P8.6, ADR 0037: the data export and account deletion (soft delete now, purge in the worker)."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import API_KEY, PASSWORD, Account, client, create_user, signed_in
from tests.support.factories import create_athlete, strava_activity
from tests.support.hevy_connections import connect_hevy, connection_of, hevy_rows
from tests.support.hevy_links import builtin_id, link_template
from tests.support.hevy_workouts import hevy_workout_json, store_hevy_workout
from tests.support.linked import link_chat
from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import ArqJobQueue
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.activities.repository import ActivityRepository
from trainsync.modules.hevy.models import LinkOrigin
from trainsync.modules.training.models import Equipment, Muscle
from trainsync.modules.training.repository import ExerciseRepository, SetValues
from trainsync.modules.users.export import SECRET_COLUMNS, owned_tables
from trainsync.modules.users.lifecycle import purge


def hevy_key(user_id: int) -> str:
    return f"hevy-key-of-user-{user_id}"


def own_template(user_id: int) -> str:
    """The id of a Hevy template the user made (a UUID at Hevy; any text here)."""
    return f"4b2e8f10-0000-4000-8000-{user_id:012d}"


def hevy_workout(user_id: int) -> dict[str, object]:
    """An invented Hevy workout of the user's (P9.14)."""
    return hevy_workout_json(
        f"9a7e3c51-0000-4000-8000-{user_id:012d}", title="Push", description=f"note {user_id}"
    )


class Strava:
    def __init__(self) -> None:
        self.deauthorized: list[int] = []

    async def deauthorize(self, athlete_id: int) -> None:
        self.deauthorized.append(athlete_id)


@pytest.fixture
async def app(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(integration_settings)
    async with LifespanManager(app):
        yield app


async def _rows_of(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> dict[str, int]:
    counts = {}
    async with sessionmaker() as session:
        for table in owned_tables():
            n = await session.scalar(
                select(func.count()).select_from(table).where(table.c.user_id == user_id)
            )
            if n:
                counts[table.name] = int(n)
    return counts


async def _seed(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], account: Account
) -> bytes:
    """One of everything for the account; returns the ciphertext of its Hevy key."""
    user_id, email = account.id, account.email
    async with signed_in(app, account) as api:
        await api.put("/v1/checkins/2026-10-18", json={"status": "rest"})
        await api.post("/v1/nutrition/foods", json={"name": f"{email} bar", "kcal_100g": 400})
        await api.patch("/v1/me/settings", json={"lang": "tr"})
        # P9.1: a sample and a day entry.
        await api.put(
            "/v1/body/measurements",
            json={"kind": "body_fat_pct", "value": 18.5, "measured_at": "2026-10-18T07:00:00Z"},
        )
        await api.put("/v1/training/body-metrics/2026-10-18", json={"weight_kg": 70 + user_id})
    athlete = await create_athlete(sessionmaker, 4000 + user_id, user_id=user_id)
    async with sessionmaker.begin() as session:
        await ActivityRepository(session).upsert_many(athlete, [strava_activity(9000 + user_id)])
    await link_chat(sessionmaker, 8000 + user_id, user_id)
    stored = await connect_hevy(
        sessionmaker,
        TokenCipher.from_settings(app.state.settings),
        user_id,
        hevy_user_id=f"hevy-account-{user_id}",
        key=hevy_key(user_id),
    )
    # P9.13: a link to a built-in, and one to an exercise the template sync made.
    async with sessionmaker.begin() as session:
        made = await ExerciseRepository(session, user_id).ensure_custom(
            f"hevy-{own_template(user_id)}",
            name="Landmine Press",
            primary_muscle=Muscle.SHOULDERS,
            secondary_muscles=[Muscle.TRICEPS],
            equipment=Equipment.MACHINE,
        )
    bench = await builtin_id(sessionmaker, "bench-press")
    await link_template(
        sessionmaker, user_id, "79D0BB3A", origin=LinkOrigin.BUILTIN, exercise_id=bench
    )
    await link_template(
        sessionmaker, user_id, own_template(user_id), origin=LinkOrigin.CREATED, exercise_id=made
    )
    # P9.14: an imported workout with its raw row, a set on a built-in and one on the exercise the
    # template sync made.
    done = datetime(2026, 11, 2, 17, 30, tzinfo=UTC)
    await store_hevy_workout(
        sessionmaker,
        user_id,
        hevy_workout(user_id),
        skipped={"not_projected_type": 1},
        sets=[
            SetValues(exercise_id=e, set_index=0, reps=8, weight_kg=Decimal(60), completed_at=done)
            for e in (bench, made)
        ],
    )
    return stored


async def test_export_has_every_row_of_mine_and_no_secret(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    alice_hevy = await _seed(app, sessionmaker, alice)
    await _seed(app, sessionmaker, bob)
    async with signed_in(app, alice) as api:
        response = await api.get("/v1/me/export")
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    document = response.json()
    assert document["account"]["email"] == alice.email
    assert "password_hash" not in document["account"]
    exported = {name: len(rows) for name, rows in document["tables"].items() if rows}
    assert exported == await _rows_of(sessionmaker, alice.id)
    assert {"activities", "daily_checkins", "foods", "user_settings", "telegram_chats"} <= set(
        exported
    )
    for rows in document["tables"].values():
        for row in rows:
            assert row["user_id"] == alice.id
            assert not SECRET_COLUMNS & set(row)
    assert "oauth_tokens" not in document["tables"]
    # Hevy (P9.12): the connection is the user's data, the key is a secret.
    assert [row["hevy_user_id"] for row in document["tables"]["hevy_connections"]] == [
        f"hevy-account-{alice.id}"
    ]
    assert "hevy_api_keys" not in document["tables"]
    # P9.13: the exercise links are the user's data too.
    links = {
        (row["hevy_template_id"], row["origin"])
        for row in document["tables"]["hevy_exercise_links"]
    }
    assert links == {("79D0BB3A", "builtin"), (own_template(alice.id), "created")}
    # P9.14: the imported workouts, with the raw copy as Hevy sent it.
    raw = {r["hevy_workout_id"]: r["raw"] for r in document["tables"].get("hevy_workouts", [])}
    assert raw == {hevy_workout(alice.id)["id"]: hevy_workout(alice.id)}
    assert [row["source"] for row in document["tables"]["workouts"]] == ["hevy"]
    # P9.1: the body measurements, Alice's own; the old table is gone.
    measured = {(r["kind"], r["source"]) for r in document["tables"].get("body_measurements", [])}
    assert measured == {("body_fat_pct", "manual"), ("weight", "manual")}
    assert "body_metrics" not in document["tables"]
    assert hevy_key(alice.id) not in response.text
    assert alice_hevy.decode() not in response.text


async def test_delete_ends_access_at_once_and_the_purge_removes_everything(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    await _seed(app, sessionmaker, alice)
    await _seed(app, sessionmaker, bob)
    bob_rows = await _rows_of(sessionmaker, bob.id)
    async with signed_in(app, alice) as api:
        assert (
            await api.request("DELETE", "/v1/me", json={"password": "wrong!"})
        ).status_code == 401
        deleted = await api.request("DELETE", "/v1/me", json={"password": PASSWORD})
        assert deleted.status_code == 204
        assert (await api.get("/v1/me")).status_code == 401  # the session ended with it
    queue: ArqJobQueue = app.state.job_queue
    jobs = [(j.function, j.args) for j in await queue.pool.queued_jobs()]
    assert ("purge_user", (alice.id,)) in jobs
    assert "telegram_chats" not in await _rows_of(sessionmaker, alice.id)  # unlinked at once

    strava = Strava()
    assert await purge(sessionmaker, strava, alice.id) == "purged"
    assert strava.deauthorized  # Strava was told while the tokens still existed
    assert await _rows_of(sessionmaker, alice.id) == {}
    assert await _rows_of(sessionmaker, bob.id) == bob_rows  # nobody else lost anything
    # `hevy_api_keys` is a secret table, which `_rows_of` leaves out.
    assert await hevy_rows(sessionmaker, alice.id) == (0, 0)
    assert await hevy_rows(sessionmaker, bob.id) == (1, 1)
    assert await purge(sessionmaker, strava, bob.id) == "not_deleted"
    # The email is free again.
    async with client(app, **{"X-API-Key": API_KEY}) as owner:
        code = (await owner.post("/v1/admin/invites", json={})).json()["code"]
    async with client(app) as anonymous:
        again = await anonymous.post(
            "/v1/auth/register",
            json={"email": alice.email, "password": PASSWORD, "invite_code": code},
        )
    assert again.status_code == 201


async def test_delete_account_stops_hevy_at_once(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    """P9.12 spec item 7: no Hevy call can be made for a deleted account, before the purge."""
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    await _seed(app, sessionmaker, alice)
    await _seed(app, sessionmaker, bob)
    async with signed_in(app, alice) as api:
        deleted = await api.request("DELETE", "/v1/me", json={"password": PASSWORD})
    assert deleted.status_code == 204
    mine = await connection_of(sessionmaker, alice.id)
    theirs = await connection_of(sessionmaker, bob.id)
    assert mine is not None
    assert theirs is not None
    assert (mine.status, theirs.status) == ("disconnecting", "active")
    assert await hevy_rows(sessionmaker, alice.id) == (1, 0)
    assert await hevy_rows(sessionmaker, bob.id) == (1, 1)
    queue: ArqJobQueue = app.state.job_queue
    jobs = [j.function for j in await queue.pool.queued_jobs()]
    assert "hevy_disconnect" not in jobs  # the purge removes the rows


async def test_the_owner_account_cannot_be_deleted(app: FastAPI) -> None:
    async with client(app, **{"X-API-Key": API_KEY}) as owner:
        response = await owner.request("DELETE", "/v1/me", json={"password": PASSWORD})
    assert response.status_code == 403
