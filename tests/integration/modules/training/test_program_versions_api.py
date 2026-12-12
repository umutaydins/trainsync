"""P9.4, ADR 0043: program versions through the routes under `/v1/training/programs`.

Every write route is classified: it changes the program's content and makes exactly one version
when the content differs, or it changes no content and makes none. A new write route fails the walk
until it is classified. Two users throughout (ADR 0035).
"""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import OWNER_ID, Account, create_user, signed_in
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.training.models import ProgramVersion
from trainsync.modules.training.program_snapshot import ProgramSnapshot, snapshot_of
from trainsync.modules.training.repository import ExerciseRepository, ProgramRepository

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 7, 18, 0, tzinfo=UTC)
PROGRAMS = "/v1/training/programs"
WRITE_METHODS = {"post", "put", "patch", "delete"}

# Every write operation under /v1/training/programs, and why it makes a version or none (R1).
MAKES_A_VERSION = {
    ("POST", PROGRAMS): "a new program's content is its version 1",
    ("PUT", f"{PROGRAMS}/{{program_id}}"): "the new content, when it differs",
    ("POST", f"{PROGRAMS}/{{program_id}}/revert"): "an earlier content, when it differs",
}
MAKES_NO_VERSION = {
    ("POST", f"{PROGRAMS}/{{program_id}}/activate"): "a state, not content",
    ("DELETE", f"{PROGRAMS}/{{program_id}}"): "the program goes, and its versions with it",
    ("POST", f"{PROGRAMS}/generate"): "a preview: nothing is saved",
}


@pytest.fixture
async def app(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(integration_settings)
    app.state.clock = lambda: NOW
    async with LifespanManager(app):
        yield app


@pytest.fixture
async def alice(sessionmaker: async_sessionmaker[AsyncSession]) -> Account:
    return await create_user(sessionmaker, "alice@example.com")


@pytest.fixture
async def bob(sessionmaker: async_sessionmaker[AsyncSession]) -> Account:
    return await create_user(sessionmaker, "bob@example.com")


async def _ids(sessionmaker: async_sessionmaker[AsyncSession], *slugs: str) -> list[int]:
    async with sessionmaker() as session:
        repo = ExerciseRepository(session, OWNER_ID)  # built-ins: every user sees them
        found = [await repo.by_slug(slug) for slug in slugs]
    return [e.id for e in found if e is not None]


def _body(name: str, days: list[tuple[str, list[int]]], sets: int = 3) -> dict[str, Any]:
    return {
        "name": name,
        "goal": "strength",
        "weeks": 8,
        "days": [
            {
                "name": day,
                "exercises": [
                    {
                        "exercise_id": e,
                        "sets": sets,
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


async def _ok(response: httpx.Response, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


async def _versions(sessionmaker: async_sessionmaker[AsyncSession]) -> list[tuple[int, int, int]]:
    """(user, program, number) of every version."""
    async with sessionmaker() as session:
        rows = await session.execute(
            select(
                ProgramVersion.user_id, ProgramVersion.program_id, ProgramVersion.version
            ).order_by(ProgramVersion.program_id, ProgramVersion.version)
        )
        return [(u, p, v) for u, p, v in rows]


async def _stored_and_rows(
    sessionmaker: async_sessionmaker[AsyncSession], account: Account, program_id: int
) -> tuple[ProgramSnapshot, ProgramSnapshot]:
    """The current version's snapshot and the content the rows hold."""
    async with sessionmaker() as session:
        repo = ProgramRepository(session, account.id)
        tree = await repo.tree(program_id)
        assert tree is not None
        version = await repo.version(program_id, tree.program.current_version)
        assert version is not None
        return ProgramSnapshot.model_validate(version.snapshot), snapshot_of(
            tree.program, tree.days
        )


def test_every_write_route_under_programs_is_classified(app: FastAPI) -> None:
    writes = {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        if path.startswith(PROGRAMS)
        for method in operations
        if method in WRITE_METHODS
    }
    assert not MAKES_A_VERSION.keys() & MAKES_NO_VERSION.keys()
    assert writes == MAKES_A_VERSION.keys() | MAKES_NO_VERSION.keys()


async def test_create_makes_exactly_one_version(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    bench, squat = await _ids(sessionmaker, "bench-press", "back-squat")
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        bobs = await _ok(await theirs.post(PROGRAMS, json=_body("B", [("Full", [squat])])), 201)
        before = await _versions(sessionmaker)
        body = _body("A", [("Upper", [bench]), ("Lower", [squat])])
        created = await _ok(await mine.post(PROGRAMS, json=body), 201)

    assert created["version"] == 1
    assert await _versions(sessionmaker) == [*before, (alice.id, created["id"], 1)]
    assert before == [(bob.id, bobs["id"], 1)]
    stored, rows = await _stored_and_rows(sessionmaker, alice, created["id"])
    assert stored == rows


async def test_replace_makes_exactly_one_version(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    bench, squat, row = await _ids(sessionmaker, "bench-press", "back-squat", "barbell-row")
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        program = await _ok(
            await mine.post(PROGRAMS, json=_body("A", [("Upper", [bench]), ("Lower", [squat])])),
            201,
        )
        bobs = await _ok(await theirs.post(PROGRAMS, json=_body("B", [("Full", [squat])])), 201)
        bobs_content = await _stored_and_rows(sessionmaker, bob, bobs["id"])
        before = await _versions(sessionmaker)
        # The program and both days, every field its own value: several rows, one version.
        body = {
            "name": "A, heavier",
            "goal": "hypertrophy",
            "weeks": 10,
            "days": [
                {
                    "name": "Upper A",
                    "weekday": 0,
                    "start_time": "18:30:00",
                    "exercises": [
                        {
                            "exercise_id": bench,
                            "sets": 4,
                            "rep_min": 6,
                            "rep_max": 10,
                            "rest_seconds": 150,
                            "start_weight_kg": 62.5,
                            "progression": "none",
                        },
                        {
                            "exercise_id": row,
                            "sets": 3,
                            "rep_min": 8,
                            "rep_max": 12,
                            "rest_seconds": 90,
                        },
                    ],
                },
                {
                    "name": "Lower",
                    "weekday": 3,
                    "start_time": "07:15:00",
                    "exercises": [
                        {
                            "exercise_id": squat,
                            "sets": 5,
                            "rep_min": 3,
                            "rep_max": 5,
                            "rest_seconds": 180,
                            "start_weight_kg": 100,
                        }
                    ],
                },
            ],
        }
        replaced = await _ok(await mine.put(f"{PROGRAMS}/{program['id']}", json=body))

    assert replaced["version"] == 2
    assert (replaced["name"], replaced["goal"], replaced["weeks"], replaced["days_per_week"]) == (
        "A, heavier",
        "hypertrophy",
        10,
        2,
    )
    assert [_as_sent(day) for day in replaced["days"]] == [_with_defaults(d) for d in body["days"]]
    assert await _versions(sessionmaker) == sorted([*before, (alice.id, program["id"], 2)])
    stored, rows = await _stored_and_rows(sessionmaker, alice, program["id"])
    assert stored == rows
    assert await _stored_and_rows(sessionmaker, bob, bobs["id"]) == bobs_content


def _as_sent(day: dict[str, Any]) -> dict[str, Any]:
    """A day of a program answer in the form of the request."""
    keys = ("sets", "rep_min", "rep_max", "rest_seconds", "start_weight_kg", "progression")
    return {
        "name": day["name"],
        "weekday": day["weekday"],
        "start_time": day["start_time"],
        "exercises": [
            {"exercise_id": e["exercise"]["id"], **{k: e[k] for k in keys}}
            for e in day["exercises"]
        ],
    }


def _with_defaults(day: dict[str, Any]) -> dict[str, Any]:
    defaults = {"start_weight_kg": None, "progression": "double"}
    return {**day, "exercises": [defaults | e for e in day["exercises"]]}


async def test_put_refuses_an_exercise_the_user_cannot_see(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    (bench,) = await _ids(sessionmaker, "bench-press")
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        program = await _ok(await mine.post(PROGRAMS, json=_body("A", [("Upper", [bench])])), 201)
        custom = {"name": "Landmine Press", "primary_muscle": "shoulders", "equipment": "barbell"}
        bobs_exercise = (await _ok(await theirs.post("/v1/training/exercises", json=custom), 201))[
            "id"
        ]
        before = await _versions(sessionmaker)

        for unknown in (bobs_exercise, 999999):
            body = _body("A", [("Upper", [bench, unknown])])
            refused = await mine.put(f"{PROGRAMS}/{program['id']}", json=body)
            assert refused.status_code == 400
            assert refused.json()["detail"] == f"unknown exercise ids: [{unknown}]"
        unchanged = await _ok(await mine.get(f"{PROGRAMS}/{program['id']}"))
        # Bob's own program may name his exercise.
        bobs = await _ok(await theirs.post(PROGRAMS, json=_body("B", [("Full", [bench])])), 201)
        body = _body("B", [("Full", [bench, bobs_exercise])])
        await _ok(await theirs.put(f"{PROGRAMS}/{bobs['id']}", json=body))

    assert unchanged == program
    assert await _versions(sessionmaker) == [
        *before,
        (bob.id, bobs["id"], 1),
        (bob.id, bobs["id"], 2),
    ]


Write = Callable[[httpx.AsyncClient, dict[str, int]], Awaitable[None]]


async def _activate(api: httpx.AsyncClient, programs: dict[str, int]) -> None:
    await _ok(await api.post(f"{PROGRAMS}/{programs['edited']}/activate"))
    await _ok(await api.post(f"{PROGRAMS}/{programs['other']}/activate"))  # two programs change
    await _ok(await api.post(f"{PROGRAMS}/{programs['other']}/activate"))


async def _delete(api: httpx.AsyncClient, programs: dict[str, int]) -> None:
    assert (await api.delete(f"{PROGRAMS}/{programs['edited']}")).status_code == 204


async def _generate(api: httpx.AsyncClient, programs: dict[str, int]) -> None:
    body = {"days_per_week": 4, "goal": "hypertrophy", "equipment": ["barbell"]}
    await _ok(await api.post(f"{PROGRAMS}/generate", json=body))


async def _read(api: httpx.AsyncClient, programs: dict[str, int]) -> None:
    await _ok(await api.post(f"{PROGRAMS}/{programs['edited']}/activate"))
    for path in ("", "/active", "/active/next-day", f"/{programs['edited']}"):
        await _ok(await api.get(f"{PROGRAMS}{path}"))


@pytest.mark.parametrize(
    ("write", "deleted"),
    [
        pytest.param(_activate, False, id="activate"),
        pytest.param(_delete, True, id="delete"),
        pytest.param(_generate, False, id="generate"),
        pytest.param(_read, False, id="reads"),
    ],
)
async def test_each_route_that_writes_no_content_makes_no_version(
    write: Write,
    deleted: bool,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
) -> None:
    bench, squat = await _ids(sessionmaker, "bench-press", "back-squat")
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        edited = await _ok(await mine.post(PROGRAMS, json=_body("A", [("Upper", [bench])])), 201)
        body = _body("A2", [("Upper", [bench, squat])])
        await _ok(await mine.put(f"{PROGRAMS}/{edited['id']}", json=body))
        other = await _ok(await mine.post(PROGRAMS, json=_body("A3", [("Full", [squat])])), 201)
        await _ok(await theirs.post(PROGRAMS, json=_body("B", [("Full", [squat])])), 201)
        before = await _versions(sessionmaker)
        assert [(p, v) for u, p, v in before if u == alice.id] == [
            (edited["id"], 1),
            (edited["id"], 2),
            (other["id"], 1),
        ]

        await write(mine, {"edited": edited["id"], "other": other["id"]})

    gone = {edited["id"]} if deleted else set()
    assert await _versions(sessionmaker) == [v for v in before if v[1] not in gone]


async def _start(api: httpx.AsyncClient, day_id: int, *, finish: bool) -> int:
    workout = await _ok(
        await api.put(f"/v1/training/workouts/{uuid.uuid4()}", json={"program_day_id": day_id}),
        201,
    )
    if finish:
        await _ok(await api.post(f"/v1/training/workouts/{workout['id']}/finish", json={}))
    workout_id: int = workout["id"]
    return workout_id


async def test_put_keeps_the_days_and_answers_the_version(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    bench, squat, row = await _ids(sessionmaker, "bench-press", "back-squat", "barbell-row")
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        days = [("Push", [bench]), ("Pull", [row]), ("Legs", [squat])]
        program = await _ok(await mine.post(PROGRAMS, json=_body("PPL", days)), 201)
        await _ok(await mine.post(f"{PROGRAMS}/{program['id']}/activate"))
        push, pull, legs = (d["id"] for d in program["days"])
        workouts = [await _start(mine, push, finish=True), await _start(mine, pull, finish=True)]
        up_next = await _ok(await mine.get(f"{PROGRAMS}/active/next-day"))
        assert (up_next["day_id"], up_next["day_index"]) == (legs, 2)

        bobs = await _ok(await theirs.post(PROGRAMS, json=_body("B", [("Full", [squat])])), 201)
        await _ok(await theirs.post(f"{PROGRAMS}/{bobs['id']}/activate"))
        bobs_workout = await _start(theirs, bobs["days"][0]["id"], finish=False)

        # Push renamed, Pull's exercises changed, Legs as it was.
        body = _body("PPL", [("Push A", [bench]), ("Pull", [row, bench]), ("Legs", [squat])])
        replaced = await _ok(await mine.put(f"{PROGRAMS}/{program['id']}", json=body))
        assert replaced["version"] == 2
        assert [d["id"] for d in replaced["days"]] == [push, pull, legs]
        assert [d["name"] for d in replaced["days"]] == ["Push A", "Pull", "Legs"]
        for workout_id, day_id in zip(workouts, (push, pull), strict=True):
            workout = await _ok(await mine.get(f"/v1/training/workouts/{workout_id}"))
            assert workout["program_day_id"] == day_id
        # The rotation goes on from the latest workout's day.
        up_next = await _ok(await mine.get(f"{PROGRAMS}/active/next-day"))
        assert (up_next["day_id"], up_next["day_index"]) == (legs, 2)

        # The same body again changes nothing: the same version, none written.
        again = await _ok(await mine.put(f"{PROGRAMS}/{program['id']}", json=body))
        assert again["version"] == 2
        assert [d["id"] for d in again["days"]] == [push, pull, legs]

        # Bob cannot replace Alice's program; his own and his workout are untouched.
        refused = await theirs.put(f"{PROGRAMS}/{program['id']}", json=_body("B", [("x", [])]))
        assert refused.status_code == 404
        bobs_after = await _ok(await theirs.get(f"{PROGRAMS}/{bobs['id']}"))
        workout = await _ok(await theirs.get(f"/v1/training/workouts/{bobs_workout}"))

    assert bobs_after == bobs | {"active": True}
    assert workout["program_day_id"] == bobs["days"][0]["id"]
    assert await _versions(sessionmaker) == [
        (alice.id, program["id"], 1),
        (alice.id, program["id"], 2),
        (bob.id, bobs["id"], 1),
    ]
