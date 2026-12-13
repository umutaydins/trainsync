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
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import OWNER_ID, Account, create_user, signed_in
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.training.models import Exercise, Program, ProgramVersion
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
    edited = f"/{programs['edited']}"
    for path in ("", "/active", "/active/next-day", edited, f"{edited}/versions"):
        await _ok(await api.get(f"{PROGRAMS}{path}"))
    await _ok(await api.get(f"{PROGRAMS}{edited}/diff", params={"from": 1, "to": 2}))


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


async def _snapshot(
    sessionmaker: async_sessionmaker[AsyncSession], account: Account, program_id: int, number: int
) -> ProgramSnapshot:
    async with sessionmaker() as session:
        version = await ProgramRepository(session, account.id).version(program_id, number)
        assert version is not None
        return ProgramSnapshot.model_validate(version.snapshot)


def _by_program(versions: list[tuple[int, int, int]]) -> list[tuple[int, int, int]]:
    return sorted(versions, key=lambda v: (v[1], v[2]))


async def test_revert_makes_exactly_one_version(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    bench, squat, row = await _ids(sessionmaker, "bench-press", "back-squat", "barbell-row")
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        first = _body("A", [("Upper", [bench]), ("Lower", [squat])])
        program = await _ok(await mine.post(PROGRAMS, json=first), 201)
        changed = _body("A, heavier", [("Upper", [bench, row]), ("Lower", [row])], sets=4)
        await _ok(await mine.put(f"{PROGRAMS}/{program['id']}", json=changed))
        bobs = await _ok(await theirs.post(PROGRAMS, json=_body("B", [("Full", [squat])])), 201)
        bobs_content = await _stored_and_rows(sessionmaker, bob, bobs["id"])
        before = await _versions(sessionmaker)
        # Back to version 1: the name and both days, several rows, one version.
        url = f"{PROGRAMS}/{program['id']}/revert"
        reverted = await _ok(await mine.post(url, json={"version": 1}))

    assert (reverted["version"], reverted["name"]) == (3, "A")
    assert await _versions(sessionmaker) == _by_program([*before, (alice.id, program["id"], 3)])
    stored, rows = await _stored_and_rows(sessionmaker, alice, program["id"])
    assert stored == rows == await _snapshot(sessionmaker, alice, program["id"], 1)
    assert await _stored_and_rows(sessionmaker, bob, bobs["id"]) == bobs_content


def _shape(program: dict[str, Any]) -> dict[str, Any]:
    """A program answer without its version and the ids of its planned exercises."""
    return {
        **{k: v for k, v in program.items() if k not in ("version", "days")},
        "days": [
            {
                **{k: v for k, v in day.items() if k not in ("id", "exercises")},
                "exercises": [{k: v for k, v in e.items() if k != "id"} for e in day["exercises"]],
            }
            for day in program["days"]
        ],
    }


async def test_revert_restores_the_snapshot_as_a_new_version(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    bench, squat, row = await _ids(sessionmaker, "bench-press", "back-squat", "barbell-row")
    first = _body("PPL", [("Push", [bench]), ("Pull", [row]), ("Legs", [squat])])
    first["days"][0] |= {"weekday": 0, "start_time": "18:00:00"}
    first["days"][2] |= {"weekday": 4, "start_time": "07:30:00"}
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        program = await _ok(await mine.post(PROGRAMS, json=first), 201)
        url = f"{PROGRAMS}/{program['id']}"
        push, pull, legs = (d["id"] for d in program["days"])
        await _ok(await mine.post(f"{url}/activate"))
        on_push = await _start(mine, push, finish=True)
        on_legs = await _start(mine, legs, finish=True)
        # Version 2: Push renamed and unscheduled, Pull with two exercises, Legs removed.
        second = _body("PPL", [("Push A", [bench]), ("Pull", [row, bench])], sets=4)
        await _ok(await mine.put(url, json=second))
        # Version 3: the program renamed.
        await _ok(await mine.put(url, json={**second, "name": "PL", "weeks": 10}))
        bobs = await _ok(await theirs.post(PROGRAMS, json=_body("B", [("Full", [squat])])), 201)

        reason = "Back to three days"
        reverted = await _ok(
            await mine.post(f"{url}/revert", json={"version": 1, "reason": reason})
        )
        assert reverted["version"] == 4
        assert _shape(reverted) == _shape(program) | {"active": True}
        # Days by place: Push and Pull keep their rows, Legs comes back as a new one.
        assert [d["id"] for d in reverted["days"][:2]] == [push, pull]
        assert reverted["days"][2]["id"] not in (push, pull, legs)
        # Push's workout keeps its day; Legs' lost it with version 2 and is not bound again.
        assert (await _ok(await mine.get(f"/v1/training/workouts/{on_push}")))[
            "program_day_id"
        ] == (push)
        assert (await _ok(await mine.get(f"/v1/training/workouts/{on_legs}")))[
            "program_day_id"
        ] is (None)

        listed = await _ok(await mine.get(f"{url}/versions"))
        none_since = await _ok(await mine.get(f"{url}/diff", params={"from": 1, "to": 4}))
        # Back to the current content, or to it again: nothing is written.
        same = await _ok(await mine.post(f"{url}/revert", json={"version": 4}))
        again = await _ok(await mine.post(f"{url}/revert", json={"version": 1, "reason": "again"}))
        bobs_after = await _ok(await theirs.get(f"{PROGRAMS}/{bobs['id']}"))

    assert [
        (v["version"], v["change_source"], v.get("reason"), v.get("restored_version"))
        for v in listed["items"]
    ] == [
        (4, "user", reason, 1),
        (3, "user", None, None),
        (2, "user", None, None),
        (1, "user", None, None),
    ]
    assert (listed["current_version"], listed["next_before"]) == (4, None)
    assert none_since["changes"] == []
    assert (same["version"], again["version"]) == (4, 4)
    assert _shape(same) == _shape(again) == _shape(reverted)
    stored, rows = await _stored_and_rows(sessionmaker, alice, program["id"])
    assert stored == rows == await _snapshot(sessionmaker, alice, program["id"], 1)
    assert bobs_after == bobs
    assert await _versions(sessionmaker) == [
        *((alice.id, program["id"], n) for n in (1, 2, 3, 4)),
        (bob.id, bobs["id"], 1),
    ]


def _numbers(page: dict[str, Any]) -> list[int]:
    return [v["version"] for v in page["items"]]


async def test_the_version_list_is_newest_first_and_keyset_paginated(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    (bench,) = await _ids(sessionmaker, "bench-press")
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        program = await _ok(await mine.post(PROGRAMS, json=_body("v1", [("Day", [bench])])), 201)
        url = f"{PROGRAMS}/{program['id']}"
        for n in range(2, 6):
            await _ok(await mine.put(url, json=_body(f"v{n}", [("Day", [bench])])))
        bobs = await _ok(await theirs.post(PROGRAMS, json=_body("B1", [("Day", [bench])])), 201)
        bobs_url = f"{PROGRAMS}/{bobs['id']}"
        await _ok(await theirs.put(bobs_url, json=_body("B2", [("Day", [bench])])))

        first = await _ok(await mine.get(f"{url}/versions", params={"limit": 2}))
        assert (_numbers(first), first["next_before"], first["current_version"]) == ([5, 4], 4, 5)
        # A version written between two pages moves nothing: the next page starts below the
        # cursor.
        await _ok(await mine.put(url, json=_body("v6", [("Day", [bench])])))
        page = {"limit": 2, "before": first["next_before"]}
        second = await _ok(await mine.get(f"{url}/versions", params=page))
        page = {"limit": 2, "before": second["next_before"]}
        third = await _ok(await mine.get(f"{url}/versions", params=page))
        exact = await _ok(await mine.get(f"{url}/versions", params={"limit": 6}))
        one_short = await _ok(await mine.get(f"{url}/versions", params={"limit": 5}))
        whole = await _ok(await mine.get(f"{url}/versions"))
        bobs_list = await _ok(await theirs.get(f"{bobs_url}/versions"))

    assert (_numbers(second), second["next_before"], second["current_version"]) == ([3, 2], 2, 6)
    assert (_numbers(third), third["next_before"]) == ([1], None)
    assert (_numbers(exact), exact["next_before"]) == ([6, 5, 4, 3, 2, 1], None)
    assert (_numbers(one_short), one_short["next_before"]) == ([6, 5, 4, 3, 2], 2)
    assert (whole["program_id"], _numbers(whole), whole["next_before"]) == (
        program["id"],
        [6, 5, 4, 3, 2, 1],
        None,
    )
    assert (bobs_list["program_id"], _numbers(bobs_list), bobs_list["current_version"]) == (
        bobs["id"],
        [2, 1],
        2,
    )


def _dose(exercise_id: int) -> dict[str, Any]:
    """A planned exercise of `_body` as a diff names it."""
    return {
        "exercise_id": exercise_id,
        "sets": 3,
        "rep_min": 8,
        "rep_max": 12,
        "rest_seconds": 90,
        "start_weight_kg": 60.0,
        "progression": "double",
    }


async def test_the_diff_names_its_exercises(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    bench, db_bench, row, squat, deadlift = await _ids(
        sessionmaker, "bench-press", "dumbbell-bench-press", "barbell-row", "back-squat", "deadlift"
    )
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        days = [("Upper", [bench, row]), ("Lower", [squat])]
        program = await _ok(await mine.post(PROGRAMS, json=_body("A", days)), 201)
        url = f"{PROGRAMS}/{program['id']}"
        # Bench swapped for its dumbbell form, a third day added.
        days = [("Upper", [db_bench, row]), ("Lower", [squat]), ("Pull", [deadlift])]
        await _ok(await mine.put(url, json=_body("A", days)))
        forward = await _ok(await mine.get(f"{url}/diff", params={"from": 1, "to": 2}))
        backward = await _ok(await mine.get(f"{url}/diff", params={"from": 2, "to": 1}))
        same = await _ok(await mine.get(f"{url}/diff", params={"from": 2, "to": 2}))
        # Bob's own program and its diff are his.
        bobs = await _ok(await theirs.post(PROGRAMS, json=_body("B", [("Full", [squat])])), 201)
        bobs_url = f"{PROGRAMS}/{bobs['id']}"
        await _ok(await theirs.put(bobs_url, json=_body("B", [("Full", [squat, row])])))
        bobs_diff = await _ok(await theirs.get(f"{bobs_url}/diff", params={"from": 1, "to": 2}))

    pull = {"name": "Pull", "weekday": None, "start_time": None, "exercises": [_dose(deadlift)]}
    swap = {"type": "exercise_swapped", "day_index": 0, "position": 0}
    assert (forward["program_id"], forward["from_version"], forward["to_version"]) == (
        program["id"],
        1,
        2,
    )
    assert forward["changes"] == [
        swap | {"before": _dose(bench), "after": _dose(db_bench)},
        {"type": "day_added", "day_index": 2, "day": pull},
    ]
    assert (backward["from_version"], backward["to_version"]) == (2, 1)
    assert backward["changes"] == [
        swap | {"before": _dose(db_bench), "after": _dose(bench)},
        {"type": "day_removed", "day_index": 2, "day": pull},
    ]
    named = sorted(
        [(bench, "bench-press"), (db_bench, "dumbbell-bench-press"), (deadlift, "deadlift")]
    )
    for answer in (forward, backward):
        assert [(e["id"], e["slug"]) for e in answer["exercises"]] == named
    assert (same["changes"], same["exercises"]) == ([], [])
    assert bobs_diff["changes"] == [
        {"type": "exercise_added", "day_index": 0, "position": 1, "exercise": _dose(row)}
    ]
    assert [e["id"] for e in bobs_diff["exercises"]] == [row]


async def test_refusals(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    (bench,) = await _ids(sessionmaker, "bench-press")
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        program = await _ok(await mine.post(PROGRAMS, json=_body("A", [("Day", [bench])])), 201)
        url = f"{PROGRAMS}/{program['id']}"
        await _ok(await mine.put(url, json=_body("A2", [("Day", [bench])])))
        bobs = await _ok(await theirs.post(PROGRAMS, json=_body("B", [("Day", [bench])])), 201)
        before = await _versions(sessionmaker)
        unchanged = await _ok(await mine.get(url))
        refused: list[tuple[str, str, dict[str, Any] | None, dict[str, Any] | None, int, str]] = [
            ("POST", f"{url}/revert", None, {"version": 3}, 404, "version not found"),
            ("GET", f"{url}/diff", {"from": 1, "to": 3}, None, 404, "version not found"),
            ("GET", f"{url}/diff", {"from": 3, "to": 1}, None, 404, "version not found"),
        ]
        # An unknown program, and Bob's, are programs that do not exist.
        for other in (999999, bobs["id"]):
            refused += [
                ("GET", f"{PROGRAMS}/{other}/versions", None, None, 404, "program not found"),
                (
                    "GET",
                    f"{PROGRAMS}/{other}/diff",
                    {"from": 1, "to": 1},
                    None,
                    404,
                    "program not found",
                ),
                (
                    "POST",
                    f"{PROGRAMS}/{other}/revert",
                    None,
                    {"version": 1},
                    404,
                    "program not found",
                ),
            ]
        refused += [
            ("POST", f"{url}/revert", None, {"version": 0}, 422, ""),
            ("POST", f"{url}/revert", None, {"version": 2, "reason": ""}, 422, ""),
            ("POST", f"{url}/revert", None, {"version": 2, "reason": "x" * 501}, 422, ""),
            ("GET", f"{url}/diff", {"to": 2}, None, 422, ""),
            ("GET", f"{url}/diff", {"from": 0, "to": 2}, None, 422, ""),
            ("GET", f"{url}/versions", {"limit": 0}, None, 422, ""),
            ("GET", f"{url}/versions", {"limit": 201}, None, 422, ""),
            ("GET", f"{url}/versions", {"before": 0}, None, 422, ""),
        ]
        for method, path, params, body, status, detail in refused:
            response = await mine.request(method, path, params=params, json=body)
            assert response.status_code == status, (method, path, params, body, response.text)
            if detail:
                assert response.json() == {"detail": detail}, (method, path, params, body)
        after = await _ok(await mine.get(url))
        bobs_after = await _ok(await theirs.get(f"{PROGRAMS}/{bobs['id']}"))

    assert after == unchanged
    assert bobs_after == bobs
    assert await _versions(sessionmaker) == before


async def test_revert_refuses_an_exercise_the_user_cannot_see(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    (bench,) = await _ids(sessionmaker, "bench-press")
    custom = {"name": "Landmine Press", "primary_muscle": "shoulders", "equipment": "barbell"}
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        exercises = "/v1/training/exercises"
        alices_exercise = (await _ok(await mine.post(exercises, json=custom), 201))["id"]
        bobs_exercise = (await _ok(await theirs.post(exercises, json=custom), 201))["id"]
        days = [("Day", [bench, alices_exercise])]
        program = await _ok(await mine.post(PROGRAMS, json=_body("A", days)), 201)
        url = f"{PROGRAMS}/{program['id']}"
        await _ok(await mine.put(url, json=_body("A", [("Day", [bench])])))
        await _ok(await mine.put(url, json=_body("A3", [("Day", [bench])])))
        # Version 1 names Alice's own exercise, deleted since (no route deletes one yet), and
        # version 2 is made to name Bob's, which no route could write.
        async with sessionmaker.begin() as session:
            await session.execute(delete(Exercise).where(Exercise.id == alices_exercise))
            second = await ProgramRepository(session, alice.id).version(program["id"], 2)
            assert second is not None
            snapshot = second.snapshot
            day = snapshot["days"][0]
            second.snapshot = {
                **snapshot,
                "days": [
                    {**day, "exercises": [{**day["exercises"][0], "exercise_id": bobs_exercise}]}
                ],
            }
        unchanged = await _ok(await mine.get(url))
        before = await _versions(sessionmaker)

        for version, unknown in ((2, bobs_exercise), (1, alices_exercise)):
            refused = await mine.post(f"{url}/revert", json={"version": version})
            assert refused.status_code == 400, (version, refused.text)
            assert refused.json() == {"detail": f"unknown exercise ids: [{unknown}]"}
        after = await _ok(await mine.get(url))

    assert after == unchanged
    assert await _versions(sessionmaker) == before


async def test_the_same_body_with_an_offset_writes_one_version(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    """P9.4's QA finding 1, closed in P9.17: the `time` column keeps `18:00:00` of
    `18:00:00+03:00`, and so does the content, so the same body sent again changes nothing."""
    (bench,) = await _ids(sessionmaker, "bench-press")
    body = _body("A", [("Upper", [bench])])
    body["days"][0] |= {"weekday": 0, "start_time": "18:00:00+03:00"}
    async with signed_in(app, alice) as mine:
        program = await _ok(await mine.post(PROGRAMS, json=body), 201)
        url = f"{PROGRAMS}/{program['id']}"
        first = await _ok(await mine.put(url, json=body))
        second = await _ok(await mine.put(url, json=body))

    assert program["version"] == first["version"] == second["version"] == 1
    assert second["days"][0]["start_time"] == "18:00:00"
    assert await _versions(sessionmaker) == [(alice.id, program["id"], 1)]
    stored, rows = await _stored_and_rows(sessionmaker, alice, program["id"])
    assert stored == rows
    assert stored.days[0].start_time is not None
    assert stored.days[0].start_time.tzinfo is None


async def _without_days(sessionmaker: async_sessionmaker[AsyncSession], account: Account) -> int:
    """A program without days and its version 1 of `[]`, as migration 0026 writes one for a
    program that had none; no route can make it (a program needs a day)."""
    async with sessionmaker.begin() as session:
        empty = Program(name="Empty", goal="strength", days_per_week=1, weeks=8)
        await ProgramRepository(session, account.id).add(empty, [])
        return empty.id


async def test_a_revert_to_a_version_without_days_is_refused(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    """P9.4's QA finding 2, closed in P9.17: such a content cannot be written (`days_per_week`
    counts the days), so the revert answers 400 and writes nothing, instead of a 500; a program
    still without days reverted to that version changes nothing and answers 200."""
    (bench,) = await _ids(sessionmaker, "bench-press")
    edited = await _without_days(sessionmaker, alice)
    still_empty = await _without_days(sessionmaker, alice)
    async with signed_in(app, alice) as mine:
        url = f"{PROGRAMS}/{edited}"
        await _ok(await mine.put(url, json=_body("Empty", [("Day", [bench])])))
        unchanged = await _ok(await mine.get(url))
        before = await _versions(sessionmaker)

        refused = await mine.post(f"{url}/revert", json={"version": 1})
        assert refused.status_code == 400, refused.text
        assert refused.json() == {"detail": "version has no days"}
        after = await _ok(await mine.get(url))
        assert await _versions(sessionmaker) == before

        same = await _ok(await mine.post(f"{PROGRAMS}/{still_empty}/revert", json={"version": 1}))

    assert unchanged["version"] == 2
    assert after == unchanged
    assert same["version"] == 1
    assert same["days"] == []
    assert await _versions(sessionmaker) == before
