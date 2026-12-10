"""Migration 0022 (P9.14, ADR 0040): `workouts.source` and `hevy_workouts`, their checks and keys,
what deleting a workout, a connection or a user does to them, and the downgrade with Hevy
workouts in place."""

import asyncio
import re
from collections.abc import Awaitable, Callable

from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from tests.support.containers import alembic_config

OWNER_ID = 1  # inserted by `clean_state`
RAW = '{"id": "invented", "title": "Push"}'

Insert = Callable[[AsyncConnection], Awaitable[object]]


async def _user(conn: AsyncConnection, email: str) -> int:
    """A user with a Hevy connection whose import state is filled in."""
    user_id: int = (
        await conn.execute(
            text(
                "INSERT INTO users (email, password_hash, display_name, role, timezone)"
                " VALUES (:email, 'x', 'Someone', 'user', 'UTC') RETURNING id"
            ),
            {"email": email},
        )
    ).scalar_one()
    await conn.execute(
        text(
            "INSERT INTO hevy_connections (user_id, hevy_user_id, backfill_started_at,"
            " backfill_cursor, backfill_finished_at, events_since, last_synced_at)"
            ' VALUES (:u, :h, now(), \'{"page": 3, "page_count": 3}\', now(), now(), now())'
        ),
        {"u": user_id, "h": f"hevy-{user_id}"},
    )
    return user_id


WORKOUT = (
    "INSERT INTO workouts (user_id, client_id, started_at, ended_at, source)"
    " VALUES (:u, gen_random_uuid(), '2026-11-02T17:00:00Z', '2026-11-02T18:00:00Z', :source)"
    " RETURNING id"
)
WORKOUT_DEFAULT_SOURCE = (
    "INSERT INTO workouts (user_id, client_id, started_at, ended_at)"
    " VALUES (:u, gen_random_uuid(), '2026-11-02T17:00:00Z', '2026-11-02T18:00:00Z')"
    " RETURNING id"
)


def _workout_insert(
    user_id: int, source: str | None
) -> Callable[[AsyncConnection], Awaitable[int]]:
    """`source` None leaves the column to its default."""

    async def insert(conn: AsyncConnection) -> int:
        sql = WORKOUT_DEFAULT_SOURCE if source is None else WORKOUT
        workout_id: int = (
            await conn.execute(text(sql), {"u": user_id, "source": source})
        ).scalar_one()
        return workout_id

    return insert


async def _workout(conn: AsyncConnection, user_id: int, source: str | None) -> int:
    return await _workout_insert(user_id, source)(conn)


async def _set(conn: AsyncConnection, user_id: int, workout_id: int, exercise_id: int) -> None:
    await conn.execute(
        text(
            "INSERT INTO workout_sets (user_id, client_id, workout_id, exercise_id, set_index,"
            " reps, weight_kg, completed_at)"
            " VALUES (:u, gen_random_uuid(), :w, :e, 0, 8, 60, '2026-11-02T17:30:00Z')"
        ),
        {"u": user_id, "w": workout_id, "e": exercise_id},
    )


def _raw(
    user_id: int,
    hevy_workout_id: str,
    workout_id: int,
    *,
    projected_sets: int = 1,
    skipped: str = '{"not_projected_type": 2}',
) -> Insert:
    async def insert(conn: AsyncConnection) -> object:
        return await conn.execute(
            text(
                "INSERT INTO hevy_workouts (user_id, hevy_workout_id, workout_id, raw,"
                " hevy_updated_at, projected_sets, skipped)"
                " VALUES (:u, :h, :w, CAST(:raw AS jsonb), '2026-11-02T18:01:00Z', :p,"
                " CAST(:s AS jsonb))"
            ),
            {
                "u": user_id,
                "h": hevy_workout_id,
                "w": workout_id,
                "raw": RAW,
                "p": projected_sets,
                "s": skipped,
            },
        )

    return insert


async def _exercise(conn: AsyncConnection, user_id: int, slug: str) -> int:
    exercise_id: int = (
        await conn.execute(
            text(
                "INSERT INTO exercises (user_id, slug, name, primary_muscle, equipment, is_custom)"
                " VALUES (:u, :slug, 'Made by the sync', 'chest', 'machine', true) RETURNING id"
            ),
            {"u": user_id, "slug": slug},
        )
    ).scalar_one()
    return exercise_id


async def _bench(conn: AsyncConnection) -> int:
    bench: int = (
        await conn.execute(
            text("SELECT id FROM exercises WHERE slug = 'bench-press' AND user_id IS NULL")
        )
    ).scalar_one()
    return bench


async def _link(
    conn: AsyncConnection, user_id: int, template_id: str, origin: str, exercise_id: int | None
) -> None:
    await conn.execute(
        text(
            "INSERT INTO hevy_exercise_links"
            " (user_id, hevy_template_id, exercise_id, hevy_title, hevy_type, origin)"
            " VALUES (:u, :t, :e, 'A template', 'weight_reps', :o)"
        ),
        {"u": user_id, "t": template_id, "e": exercise_id, "o": origin},
    )


async def _checkin(conn: AsyncConnection, user_id: int, workout_id: int) -> None:
    await conn.execute(
        text(
            "INSERT INTO daily_checkins (user_id, date, status, workout_id)"
            " VALUES (:u, '2026-11-02', 'done', :w)"
        ),
        {"u": user_id, "w": workout_id},
    )


async def _count(conn: AsyncConnection, sql: str, **params: object) -> int:
    count: int = (await conn.execute(text(sql), params)).scalar_one()
    return count


async def _refused_by(engine: AsyncEngine, insert: Insert) -> str | None:
    """The name of the constraint that refused the insert; None when it passed."""
    try:
        async with engine.begin() as conn:
            await insert(conn)
    except IntegrityError as exc:
        found = re.search(r'constraint "(\w+)"', str(exc.orig))
        return found.group(1) if found else str(exc.orig)
    return None


async def _rows_of(conn: AsyncConnection, user_id: int) -> dict[str, int]:
    tables = (
        "workouts",
        "workout_sets",
        "hevy_workouts",
        "hevy_exercise_links",
        "hevy_connections",
        "exercises",
        "daily_checkins",
    )
    return {
        table: await _count(conn, f"SELECT count(*) FROM {table} WHERE user_id = :u", u=user_id)  # noqa: S608
        for table in tables
    }


async def test_the_tables_enforce_their_rules(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        user = await _user(conn, "lifter@example.com")
        bench = await _bench(conn)
        hevy = await _workout(conn, user, "hevy")
        spare = await _workout(conn, user, "hevy")
        app = await _workout(conn, user, None)
        owners = await _workout(conn, OWNER_ID, "hevy")
        assert await conn.scalar(text("SELECT source FROM workouts WHERE id = :w"), {"w": app}) == (
            "app"
        )
        defaults = (
            await conn.execute(
                text(
                    "INSERT INTO hevy_workouts (user_id, hevy_workout_id, workout_id, raw,"
                    " hevy_updated_at, projected_sets)"
                    " VALUES (:u, 'H-1', :w, CAST(:raw AS jsonb), now(), 1)"
                    " RETURNING skipped, synced_at IS NOT NULL"
                ),
                {"u": user, "w": hevy, "raw": RAW},
            )
        ).one()
        assert tuple(defaults) == ({}, True)

    refused = {
        "a source other than app and hevy": (_workout_insert(user, "strava"), "ck_workouts_source"),
        "a negative count of projected sets": (
            _raw(user, "H-2", spare, projected_sets=-1),
            "ck_hevy_workouts_projected_sets",
        ),
        "skip counts that are not an object": (
            _raw(user, "H-3", spare, skipped="[]"),
            "ck_hevy_workouts_skipped",
        ),
        "a second row for one user and Hevy workout": (
            _raw(user, "H-1", spare),
            "pk_hevy_workouts",
        ),
        "a second raw row for one workout": (
            _raw(user, "H-4", hevy),
            "uq_hevy_workouts_workout_id",
        ),
        "no connection to hang it on": (
            _raw(OWNER_ID, "H-5", owners),
            "fk_hevy_workouts_user_id_hevy_connections",
        ),
        "a workout that does not exist": (
            _raw(user, "H-6", 0),
            "fk_hevy_workouts_workout_id_workouts",
        ),
    }
    found = {rule: await _refused_by(engine, insert) for rule, (insert, _) in refused.items()}
    assert found == {rule: name for rule, (_, name) in refused.items()}

    raw_rows = "SELECT count(*) FROM hevy_workouts WHERE user_id = :u"
    sets = "SELECT count(*) FROM workout_sets WHERE user_id = :u"
    async with engine.begin() as conn:
        # A `deleted` event: the workout goes, its sets and its raw row with it.
        await _set(conn, user, hevy, bench)
        await conn.execute(text("DELETE FROM workouts WHERE id = :w"), {"w": hevy})
        assert await _count(conn, raw_rows, u=user) == 0
        assert await _count(conn, sets, u=user) == 0

    async with engine.begin() as conn:
        # The connection goes: its raw rows with it, the workouts stay (`hevy_disconnect` deletes
        # them in a statement of its own).
        await _raw(user, "H-7", spare)(conn)
        await conn.execute(text("DELETE FROM hevy_connections WHERE user_id = :u"), {"u": user})
        assert await _count(conn, raw_rows, u=user) == 0
        workouts = "SELECT count(*) FROM workouts WHERE user_id = :u"
        assert await _count(conn, workouts, u=user) == 2

    # The purge's one `DELETE FROM users` commits with a Hevy workout in place: its set is on an
    # exercise the template sync made, a `created` and a `pending` link exist, and a check-in names
    # it. `hevy_workouts` is reached at the second cascade level through `hevy_connections` and
    # through `workouts`, both cascades, so no key refuses it (ADR 0040).
    async with engine.begin() as conn:
        gone = await _user(conn, "gone@example.com")
        made = await _exercise(conn, gone, "hevy-4b2e8f10")
        await _link(conn, gone, "T-created", "created", made)
        await _link(conn, gone, "T-pending", "pending", None)
        workout = await _workout(conn, gone, "hevy")
        await _set(conn, gone, workout, made)
        await _raw(gone, "H-1", workout)(conn)
        await _checkin(conn, gone, workout)
        kept = await _rows_of(conn, user)
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": gone})
    async with engine.connect() as conn:
        assert set((await _rows_of(conn, gone)).values()) == {0}
        assert await _rows_of(conn, user) == kept


async def _seed_for_the_downgrade(url: str) -> tuple[int, int]:
    """A user with an app workout and two Hevy workouts, each with a set, a check-in naming the
    first Hevy workout and a link. Returns (user, app workout)."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            user = await _user(conn, "rolled-back@example.com")
            bench = await _bench(conn)
            await _link(conn, user, "T-1", "builtin", bench)
            app = await _workout(conn, user, None)
            await _set(conn, user, app, bench)
            for n in (1, 2):
                hevy = await _workout(conn, user, "hevy")
                await _set(conn, user, hevy, bench)
                await _raw(user, f"H-{n}", hevy)(conn)
                if n == 1:
                    await _checkin(conn, user, hevy)
    finally:
        await engine.dispose()
    return user, app


async def _state(url: str, user_id: int) -> dict[str, object]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            params = {"u": user_id}
            workouts = (
                await conn.execute(
                    text("SELECT id FROM workouts WHERE user_id = :u ORDER BY id"), params
                )
            ).scalars()
            source_column = await conn.scalar(
                text(
                    "SELECT count(*) FROM information_schema.columns"
                    " WHERE table_name = 'workouts' AND column_name = 'source'"
                )
            )
            import_state = (
                await conn.execute(
                    text(
                        "SELECT backfill_started_at, backfill_cursor, backfill_finished_at,"
                        " events_since, last_synced_at FROM hevy_connections WHERE user_id = :u"
                    ),
                    params,
                )
            ).one()
            return {
                "workouts": list(workouts),
                "sets": await _count(
                    conn, "SELECT count(*) FROM workout_sets WHERE user_id = :u", u=user_id
                ),
                "check-in": tuple(
                    (
                        await conn.execute(
                            text("SELECT date, workout_id FROM daily_checkins WHERE user_id = :u"),
                            params,
                        )
                    ).one()
                ),
                "table": await conn.scalar(text("SELECT to_regclass('public.hevy_workouts')")),
                "source column": source_column == 1,
                "import state": tuple(import_state),
                "links": await _count(
                    conn, "SELECT count(*) FROM hevy_exercise_links WHERE user_id = :u", u=user_id
                ),
            }
    finally:
        await engine.dispose()


def test_0022_down_and_up_with_hevy_workouts_in_place(pg_url: str) -> None:
    config = alembic_config(pg_url)
    user, app = asyncio.run(_seed_for_the_downgrade(pg_url))
    before = asyncio.run(_state(pg_url, user))
    assert len(before["workouts"]) == 3  # type: ignore[arg-type]
    assert before["import state"] != (None,) * 5
    try:
        command.downgrade(config, "0021")
        down = asyncio.run(_state(pg_url, user))
        # The Hevy workouts and their sets are gone, the check-in keeps its day, the import
        # starts again after the next upgrade; the app workout, the connection and the links stay.
        assert down == {
            **before,
            "workouts": [app],
            "sets": 1,
            "check-in": (before["check-in"][0], None),  # type: ignore[index]
            "table": None,
            "source column": False,
            "import state": (None,) * 5,
        }
        command.upgrade(config, "0022")
        up = asyncio.run(_state(pg_url, user))
        assert up == {**down, "table": "hevy_workouts", "source column": True}
    finally:
        command.upgrade(config, "head")
