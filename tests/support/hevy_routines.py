"""The routine push's tests (P9.17): a user's active program made through the API, the switch,
the user's mapping rows as plain values, the routines a connection made, and what fake_hevy
answered and holds."""

from typing import Any

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_hevy.seed import FakeAccount
from tests.support.accounts import OWNER_ID, Account
from tests.support.hevy_connections import connect_hevy
from trainsync.core.crypto import TokenCipher
from trainsync.modules.hevy.models import HevyConnection
from trainsync.modules.hevy.routine_repository import HevyRoutineRepository, RoutineRow
from trainsync.modules.training.models import ProgramDay
from trainsync.modules.training.repository import ExerciseRepository

PROGRAMS = "/v1/training/programs"
PROGRAM = "Strength Block"

# (day name, exercises by slug or by a custom exercise's name), by place.
Days = list[tuple[str, list[str]]]


async def exercise_ids(sessionmaker: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """The built-in bench press and back squat, by slug."""
    async with sessionmaker() as session:
        repo = ExerciseRepository(session, OWNER_ID)  # built-ins: every user sees them
        found = {slug: await repo.by_slug(slug) for slug in ("bench-press", "back-squat")}
    return {slug: e.id for slug, e in found.items() if e is not None}


def program_body(ids: dict[str, int], days: Days, name: str = PROGRAM) -> dict[str, object]:
    """`ProgramIn` for these days: 3 sets of 8 to 12 reps, 90 s rest, 60 kg to start."""
    return {
        "name": name,
        "goal": "strength",
        "weeks": 8,
        "days": [
            {
                "name": day,
                "exercises": [
                    {
                        "exercise_id": ids[e],
                        "sets": 3,
                        "rep_min": 8,
                        "rep_max": 12,
                        "rest_seconds": 90,
                        "start_weight_kg": 60,
                    }
                    for e in exercises
                ],
            }
            for day, exercises in days
        ],
    }


async def active_program(
    api: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    days: Days,
    name: str = PROGRAM,
) -> list[int]:
    """An active program of these days (a name that is no built-in's slug becomes a custom
    exercise of the user's); its day ids by place."""
    ids = await exercise_ids(sessionmaker)
    for _, exercises in days:
        for slug in exercises:
            if slug not in ids:
                body = {"name": slug, "primary_muscle": "shoulders", "equipment": "barbell"}
                made = await api.post("/v1/training/exercises", json=body)
                assert made.status_code == 201, made.text
                ids[slug] = made.json()["id"]
    created = await api.post(PROGRAMS, json=program_body(ids, days, name))
    assert created.status_code == 201, created.text
    program_id = created.json()["id"]
    assert (await api.post(f"{PROGRAMS}/{program_id}/activate")).status_code == 200
    return await day_ids_of(sessionmaker, program_id)


async def day_ids_of(sessionmaker: async_sessionmaker[AsyncSession], program_id: int) -> list[int]:
    async with sessionmaker() as session:
        found = await session.scalars(
            select(ProgramDay.id)
            .where(ProgramDay.program_id == program_id)
            .order_by(ProgramDay.day_index)
        )
        return list(found)


async def program_of(sessionmaker: async_sessionmaker[AsyncSession], day_id: int) -> int:
    async with sessionmaker() as session:
        found = await session.scalar(select(ProgramDay.program_id).where(ProgramDay.id == day_id))
    assert found is not None
    return int(found)


async def connect_pushing(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    user: Account,
    key: str,
    *,
    push: bool = True,
) -> None:
    """The user connected with this fake key, the push switched on unless `push` is false."""
    await connect_hevy(sessionmaker, cipher, user.id, hevy_user_id=f"hevy-{user.id}", key=key)
    await switch_push(sessionmaker, user.id, push)


async def switch_push(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int, on: bool
) -> None:
    async with sessionmaker.begin() as session:
        await session.execute(
            update(HevyConnection).where(HevyConnection.user_id == user_id).values(push_routines=on)
        )


async def routine_rows(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int
) -> list[RoutineRow]:
    """The user's mapping rows, by program day id."""
    async with sessionmaker() as session:
        rows = await HevyRoutineRepository(session, user_id).rows()
    return [rows[k] for k in sorted(rows)]


async def routines_made(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> int:
    """The connection's `routines_created`."""
    async with sessionmaker() as session:
        found = await session.get(HevyConnection, user_id, populate_existing=True)
        assert found is not None
        return found.routines_created


async def fake_requests(fake: httpx.AsyncClient) -> dict[str, dict[str, int]]:
    """fake_hevy's answers by endpoint and status."""
    stats: dict[str, dict[str, int]] = (await fake.get("/_control/stats")).json()["requests"]
    return stats


def requests_between(
    before: dict[str, dict[str, int]], after: dict[str, dict[str, int]]
) -> dict[str, dict[str, int]]:
    """The answers between two reads of the stats."""
    found: dict[str, dict[str, int]] = {}
    for endpoint, statuses in after.items():
        for status, count in statuses.items():
            new = count - before.get(endpoint, {}).get(status, 0)
            if new:
                found.setdefault(endpoint, {})[status] = new
    return found


def ours(account: FakeAccount, title: str = PROGRAM) -> tuple[list[int], list[Any]]:
    """The account's folders with this title, and the routines in them, as the fake keeps them."""
    folders = [f.id for f in account.folders.values() if f.title == title]
    routines = [r for r in account.routines.values() if r.folder_id in folders]
    return folders, routines
