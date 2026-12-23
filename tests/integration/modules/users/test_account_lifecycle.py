"""P8.6, ADR 0037: the data export and account deletion (soft delete now, purge in the worker)."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from tests.support.accounts import API_KEY, PASSWORD, Account, client, create_user, signed_in
from tests.support.apple_health import REFUSED, new_token, ok, send
from tests.support.factories import create_athlete, strava_activity
from tests.support.health_imports import files_of, open_through_api, put_piece
from tests.support.hevy_connections import connect_hevy, connection_of, hevy_rows
from tests.support.hevy_links import builtin_id, link_template
from tests.support.hevy_workouts import hevy_workout_json, store_hevy_workout
from tests.support.linked import link_chat
from tests.support.proposals import (
    add_nutrition_proposal,
    add_proposal,
    draft_reason,
    protein_target,
    sets_change,
    volume_reason,
)
from trainsync.core.crypto import TokenCipher
from trainsync.core.jobs import ArqJobQueue
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.activities.repository import ActivityRepository
from trainsync.modules.hevy.models import HevyRoutine, LinkOrigin
from trainsync.modules.proposals.models import Proposal, ProposalSource
from trainsync.modules.training.models import Equipment, Muscle, ProgramDay, ProgramVersion
from trainsync.modules.training.repository import ExerciseRepository, SetValues
from trainsync.modules.users.export import INTERNAL_COLUMNS, SECRET_COLUMNS, owned_tables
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


async def _phone(app: FastAPI, account: Account) -> str:
    """P9.2: a health token of the account, which brought two totals of one day; the header value
    to send."""
    authorization = await new_token(app, account)
    steps = f"steps | {8000 + account.id} | count | 2026-10-18"
    energy = "active energy | 412.3 | kcal | 2026-10-18"
    assert (await ok(await send(app, authorization, steps, energy)))["inserted"] == 2
    return authorization


async def _seed(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], account: Account
) -> bytes:
    """One of everything for the account; returns the ciphertext of its Hevy key."""
    user_id, email = account.id, account.email
    bench = await builtin_id(sessionmaker, "bench-press")
    async with signed_in(app, account) as api:
        await api.put("/v1/checkins/2026-10-18", json={"status": "rest"})
        # P9.4: a program, which has its version 1, and a workout started from its first day.
        planned = {"exercise_id": bench, "sets": 3, "rep_min": 5, "rep_max": 8, "rest_seconds": 90}
        program = await api.post(
            "/v1/training/programs",
            json={
                "name": f"Plan {user_id}",
                "goal": "strength",
                "days": [{"name": "A", "exercises": [planned]}],
            },
        )
        assert program.status_code == 201, program.text
        day = program.json()["days"][0]["id"]
        started = await api.put(
            f"/v1/training/workouts/{uuid.uuid4()}",
            json={"started_at": "2026-10-18T17:00:00Z", "program_day_id": day},
        )
        assert started.status_code == 201, started.text
        # Edited after the start: version 2; the workout keeps version 1.
        edited = await api.put(
            f"/v1/training/programs/{program.json()['id']}",
            json={
                "name": f"Plan {user_id}",
                "goal": "strength",
                "days": [{"name": "A", "exercises": [{**planned, "sets": 4}]}],
            },
        )
        assert edited.status_code == 200, edited.text
        # P9.5: three proposals: one rejected with the user's note, one approved (version 3) and
        # one pending, the program's last. P9.7: that one is a draft the user asked for.
        for sets, decision, body in (
            (4, "reject", {"note": f"note {user_id}"}),
            (4, "approve", {}),
            (5, None, None),
        ):
            source = ProposalSource.RULES if decision else ProposalSource.LLM
            proposal = await add_proposal(
                sessionmaker,
                user_id,
                program.json()["id"],
                [sets_change(bench, sets, sets + 1)],
                [volume_reason() if decision else draft_reason(bench)],
                base_version=2 if decision else 3,
                source=source,
            )
            if decision:
                decided = await api.post(f"/v1/proposals/{proposal}/{decision}", json=body)
                assert decided.status_code == 200, decided.text
        # P9.6: the protein target the user typed, and the one of a proposal they approved toward
        # their weight goal.
        typed = {"sex": "male", "birth_year": 1991, "height_cm": 180, "activity_baseline": "light"}
        protein = 100 + user_id
        saved = await api.put("/v1/nutrition/profile", json={**typed, "protein_target_g": protein})
        assert saved.status_code == 200, saved.text
        goal = await api.post("/v1/goals", json={"kind": "weight", "target": 60 + user_id})
        assert goal.status_code == 201, goal.text
        # Dated on the day the approval judges it: from eight days after its date it is refused
        # (ADR 0046). The accounts are in UTC, as the app's clock is.
        targets = await add_nutrition_proposal(
            sessionmaker, user_id, [protein_target(protein)], review_date=app.state.clock().date()
        )
        decided = await api.post(f"/v1/proposals/{targets}/approve", json={})
        assert decided.status_code == 200, decided.text
        await api.post("/v1/nutrition/foods", json={"name": f"{email} bar", "kcal_100g": 400})
        await api.patch("/v1/me/settings", json={"lang": "tr", "auto_apply_minor": True})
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
    # P9.1: an `e1rm` goal on the exercise the template sync made: the user's own, so the purge
    # deletes the goal and the exercise it names in one statement.
    async with signed_in(app, account) as api:
        goal = await api.post("/v1/goals", json={"kind": "e1rm", "target": 80, "exercise_id": made})
        assert goal.status_code == 201, goal.text
    await link_template(
        sessionmaker, user_id, "79D0BB3A", origin=LinkOrigin.BUILTIN, exercise_id=bench
    )
    await link_template(
        sessionmaker, user_id, own_template(user_id), origin=LinkOrigin.CREATED, exercise_id=made
    )
    # P9.17: the routine trainsync keeps at Hevy for the first day of the program.
    async with sessionmaker.begin() as session:
        day = await session.scalar(
            select(ProgramDay.id).where(ProgramDay.user_id == user_id).order_by(ProgramDay.id)
        )
        session.add(
            HevyRoutine(
                user_id=user_id,
                program_day_id=day,
                hevy_routine_id=f"routine-of-{user_id}",
                hevy_folder_id=4711,
                program_version=1,
                payload_hash=bytes(range(32)),
                pushed_at=datetime(2026, 11, 2, 18, 0, tzinfo=UTC),
            )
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
    alice_phone, _ = await _phone(app, alice), await _phone(app, bob)
    # P9.3: an import of an Apple Health export each, uploading.
    alices_import, alice_upload = await open_through_api(app, alice, 1024)
    await open_through_api(app, bob, 2048)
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
            assert not (SECRET_COLUMNS | INTERNAL_COLUMNS) & set(row)
    assert "oauth_tokens" not in document["tables"]
    # Hevy (P9.12): the connection is the user's data, the key is a secret.
    assert [row["hevy_user_id"] for row in document["tables"]["hevy_connections"]] == [
        f"hevy-account-{alice.id}"
    ]
    assert "hevy_api_keys" not in document["tables"]
    # P9.17: the routine mapping and the push's state on the connection.
    (routine,) = document["tables"]["hevy_routines"]
    assert routine["hevy_routine_id"] == f"routine-of-{alice.id}"
    assert "payload_hash" not in routine
    assert {"push_routines", "routines_created", "routine_writes"} <= set(
        document["tables"]["hevy_connections"][0]
    )
    # P9.13: the exercise links are the user's data too.
    links = {
        (row["hevy_template_id"], row["origin"])
        for row in document["tables"]["hevy_exercise_links"]
    }
    assert links == {("79D0BB3A", "builtin"), (own_template(alice.id), "created")}
    # P9.14: the imported workouts, with the raw copy as Hevy sent it.
    raw = {r["hevy_workout_id"]: r["raw"] for r in document["tables"].get("hevy_workouts", [])}
    assert raw == {hevy_workout(alice.id)["id"]: hevy_workout(alice.id)}
    workouts = {row["source"]: row for row in document["tables"]["workouts"]}
    assert sorted(workouts) == ["app", "hevy"]
    # P9.4: the program's versions as stored, Alice's only, and the version her workout started
    # under; an imported workout has none.
    async with sessionmaker() as session:
        mine = list(
            await session.scalars(
                select(ProgramVersion)
                .where(ProgramVersion.user_id == alice.id)
                .order_by(ProgramVersion.version)
            )
        )
    assert [(v.version, v.change_source) for v in mine] == [
        (1, "user"),
        (2, "user"),
        (3, "engine"),  # P9.5: the approval
    ]
    assert sorted(
        (r["id"], r["program_id"], r["version"], r["change_source"], r["snapshot"])
        for r in document["tables"]["program_versions"]
    ) == [(v.id, v.program_id, v.version, v.change_source, v.snapshot) for v in mine]
    assert [r["id"] for r in document["tables"]["programs"]] == [mine[0].program_id]
    assert workouts["app"]["program_version_id"] == mine[0].id
    assert workouts["hevy"]["program_version_id"] is None
    # P9.5: Alice's proposals as stored, with her note, and her choice on minor changes.
    async with sessionmaker() as session:
        proposals = list(
            await session.scalars(
                select(Proposal).where(Proposal.user_id == alice.id).order_by(Proposal.id)
            )
        )
    assert [
        (r["id"], r["status"], r["note"], r["applied_version"], r["applied_changes"])
        for r in document["tables"].get("proposals", [])
    ] == [
        (proposals[0].id, "rejected", f"note {alice.id}", None, None),
        (proposals[1].id, "approved", None, 3, [0]),
        (proposals[2].id, "pending", None, None, None),
        (proposals[3].id, "approved", None, None, [0]),
    ]
    # P9.7: which of them the user asked a language model for.
    assert [r["source"] for r in document["tables"]["proposals"]] == [
        "rules",
        "rules",
        "llm",
        "rules",
    ]
    # P9.6: the last is the one record of the target the approval replaced (A8).
    (change,) = proposals[3].payload
    assert (proposals[3].kind, change["change"]["before"]) == ("nutrition", 100 + alice.id)
    (profile,) = document["tables"]["nutrition_profile"]
    assert profile["protein_target_g"] == change["change"]["after"] == 130
    assert [(r["payload"], r["reasons"]) for r in document["tables"]["proposals"]] == [
        (p.payload, p.reasons) for p in proposals
    ]
    assert [r["auto_apply_minor"] for r in document["tables"]["user_settings"]] == [True]
    # P9.1: the body measurements, Alice's own; the old table is gone.
    measured = {(r["kind"], r["source"]) for r in document["tables"].get("body_measurements", [])}
    assert measured == {("body_fat_pct", "manual"), ("weight", "manual")}
    assert "body_metrics" not in document["tables"]
    # P9.1: the goals, Alice's own, one of them on her own exercise.
    own_exercises = {row["id"] for row in document["tables"]["exercises"]}
    goals = document["tables"].get("goals", [])
    assert [(r["kind"], r["exercise_id"] in own_exercises) for r in goals] == [
        ("weight", False),
        ("e1rm", True),
    ]
    # P9.2: what her phone sent and when, and that she has a token: not what it is, nor its hash.
    totals = document["tables"]["daily_totals"]
    assert sorted((r["kind"], r["date"], r["value"], r["source"]) for r in totals) == [
        ("active_kcal", "2026-10-18", 412.3, "apple_health"),
        ("steps", "2026-10-18", 8000.0 + alice.id, "apple_health"),
    ]
    (token,) = document["tables"]["health_ingest_tokens"]
    assert set(token) == {"user_id", "created_at", "last_request_at", "last_data_at"}
    assert token["last_request_at"] == token["last_data_at"] > token["created_at"]
    assert alice_phone.removeprefix("Bearer ") not in response.text
    # P9.3: her import, as it stands, without its token's hash.
    (health_import,) = document["tables"]["health_imports"]
    assert (health_import["id"], health_import["state"]) == (alices_import, "uploading")
    assert health_import["size_bytes"] == 1024
    assert "token_hash" not in health_import
    assert alice_upload.removeprefix("Bearer ") not in response.text
    assert hevy_key(alice.id) not in response.text
    assert alice_hevy.decode() not in response.text


async def test_delete_ends_access_at_once_and_the_purge_removes_everything(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    await _seed(app, sessionmaker, alice)
    await _seed(app, sessionmaker, bob)
    alice_phone, bob_phone = await _phone(app, alice), await _phone(app, bob)
    # P9.3: an import each, uploading, with its file.
    alices_import, alice_upload = await open_through_api(app, alice, 1024)
    bobs_import, _ = await open_through_api(app, bob, 2048)
    bob_rows = await _rows_of(sessionmaker, bob.id)
    # P9.1: both have measurements and goals, so the purge below has them to remove.
    for rows in (bob_rows, await _rows_of(sessionmaker, alice.id)):
        assert {"body_measurements": 2, "goals": 2}.items() <= rows.items()
        # P9.4: a program with its versions, and a workout started under the first. P9.5: three
        # proposals, one of them approved (the third version). P9.6: one of a protein target.
        assert {"programs": 1, "program_versions": 3, "workouts": 2}.items() <= rows.items()
        assert {"proposals": 4, "nutrition_profile": 1}.items() <= rows.items()
        assert {"health_ingest_tokens": 1, "daily_totals": 2}.items() <= rows.items()  # P9.2
        assert rows["health_imports"] == 1  # P9.3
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
    left = await _rows_of(sessionmaker, alice.id)
    assert "telegram_chats" not in left  # unlinked at once
    # P9.2: so is her phone, whose totals the purge removes; Bob's still sends.
    assert ("health_ingest_tokens" in left, left["daily_totals"]) == (False, 2)
    refused = await send(app, alice_phone, "steps | 9000 | count | 2026-10-18")
    assert (refused.status_code, refused.content) == (401, REFUSED)
    # P9.3: her import is cancelled and its file gone at once, its token with it; Bob's stays.
    async with sessionmaker() as session:
        states = dict(
            (await session.execute(text("SELECT id, state FROM health_imports ORDER BY id"))).all()
        )
    assert states == {alices_import: "cancelled", bobs_import: "uploading"}
    assert sorted(p.name for p in files_of(app).iterdir()) == [str(bobs_import)]
    late = await put_piece(app, alice_upload, alices_import, 0, b"PK\x03\x04")
    assert late.status_code == 401

    strava = Strava()
    assert await purge(sessionmaker, strava, alice.id, imports_dir=files_of(app)) == "purged"
    assert strava.deauthorized  # Strava was told while the tokens still existed
    assert await _rows_of(sessionmaker, alice.id) == {}
    assert await _rows_of(sessionmaker, bob.id) == bob_rows  # nobody else lost anything
    assert (await ok(await send(app, bob_phone, "steps | 9000 | count | 2026-10-18")))["updated"]
    # `hevy_api_keys` is a secret table, which `_rows_of` leaves out.
    assert await hevy_rows(sessionmaker, alice.id) == (0, 0)
    assert await hevy_rows(sessionmaker, bob.id) == (1, 1)
    assert await purge(sessionmaker, strava, bob.id, imports_dir=files_of(app)) == "not_deleted"
    # The email is free again.
    async with client(app, **{"X-API-Key": API_KEY}) as owner:
        code = (await owner.post("/v1/admin/invites", json={})).json()["code"]
    async with client(app) as anonymous:
        again = await anonymous.post(
            "/v1/auth/register",
            json={"email": alice.email, "password": PASSWORD, "invite_code": code},
        )
    assert again.status_code == 201


# The tables whose rows a `DELETE FROM users` removes by cascade, in the order PostgreSQL fires
# their keys' triggers: by trigger name, which holds the trigger's object id as text. Two keys
# created one after the other fire in that order; after the migration tests' rounds the counter can
# have reached another number of digits, so a key re-created alone may still sort first.
CASCADE_ORDER = text(
    """
    SELECT c.conrelid::regclass::text
    FROM pg_trigger AS t JOIN pg_constraint AS c ON c.oid = t.tgconstraint
    WHERE t.tgrelid = 'users'::regclass AND t.tgfoid = '"RI_FKey_cascade_del"'::regproc
      AND c.conname IN ('fk_goals_user_id_users', 'fk_exercises_user_id_users')
    ORDER BY t.tgname
    """
)


COUNT_USERS = text("SELECT count(*) FROM users WHERE id = :user")
USER_KEYS = {"exercises": "fk_exercises_user_id_users", "goals": "fk_goals_user_id_users"}


async def _recreate_key(conn: AsyncConnection, table: str, name: str) -> None:
    """Drops the key and adds it again as it was, with a new object id."""
    definition = await conn.scalar(
        text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :name"),
        {"name": name},
    )
    await conn.execute(text(f"ALTER TABLE {table} DROP CONSTRAINT {name}"))
    await conn.execute(text(f"ALTER TABLE {table} ADD CONSTRAINT {name} {definition}"))


@pytest.mark.parametrize(
    "order",
    [["exercises", "goals"], ["goals", "exercises"]],
    ids=["the exercises' cascade first", "the goals' cascade first"],
)
async def test_the_purge_passes_whichever_key_was_created_first(
    app: FastAPI,
    engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
    order: list[str],
) -> None:
    """P9.1 (plan 1.1): a goal's plain key to the user's own exercise does not stop the purge's
    one `DELETE FROM users`, whichever of the two cascades runs first. The schema change is made
    in a transaction that is rolled back."""
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    await _seed(app, sessionmaker, alice)
    await _seed(app, sessionmaker, bob)
    bob_rows = await _rows_of(sessionmaker, bob.id)
    async with signed_in(app, alice) as api:
        assert (
            await api.request("DELETE", "/v1/me", json={"password": PASSWORD})
        ).status_code == 204
    async with engine.connect() as conn:
        outer = await conn.begin()
        try:
            for table in order:
                await _recreate_key(conn, table, USER_KEYS[table])
            assert list(await conn.scalars(CASCADE_ORDER)) == order
            in_outer = async_sessionmaker(
                bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
            )
            purged = await purge(in_outer, Strava(), alice.id, imports_dir=files_of(app))
            assert purged == "purged"
            assert await _counts(conn, alice.id) == {"goals": 0, "body_measurements": 0}
            assert await _counts(conn, bob.id) == {"goals": 2, "body_measurements": 2}
            assert await conn.scalar(COUNT_USERS, {"user": alice.id}) == 0
        finally:
            await outer.rollback()
    assert await _rows_of(sessionmaker, bob.id) == bob_rows


async def _counts(conn: AsyncConnection, user_id: int) -> dict[str, int]:
    found = {}
    for name in ("goals", "body_measurements"):
        count = text(f"SELECT count(*) FROM {name} WHERE user_id = :user")  # noqa: S608
        found[name] = int(await conn.scalar(count, {"user": user_id}) or 0)
    return found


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
