"""P9.1, ADR 0042: `/v1/goals`, the caller's goals (create, list, get, update, delete).

At most one active goal per user and kind, and per exercise for `e1rm` (`409`); an `e1rm` goal
names a built-in exercise or one of the caller's own (`400` otherwise); `PATCH` never changes the
kind or the exercise and refuses an explicit null for `target` and `active` (A18). Two users
throughout (ADR 0035): another user's goal answers as one that does not exist. Invented users
and targets only.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_strava.clock import FakeClock
from tests.support.accounts import Account, create_user, signed_in
from tests.support.hevy_links import builtin_id
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.stats.models import Goal

GOALS = "/v1/goals"
NOW = datetime(2026, 10, 1, 8, 0, tzinfo=UTC)
MISSING = 987654  # no goal has this id


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(NOW)


@pytest.fixture
async def app(integration_settings: Settings, clock: FakeClock) -> AsyncIterator[FastAPI]:
    app = create_app(integration_settings)
    app.state.clock = clock.now
    async with LifespanManager(app):
        yield app


@pytest.fixture
async def alice(sessionmaker: async_sessionmaker[AsyncSession]) -> Account:
    return await create_user(sessionmaker, "alice@example.com", timezone="Europe/Istanbul")


@pytest.fixture
async def bob(sessionmaker: async_sessionmaker[AsyncSession]) -> Account:
    return await create_user(sessionmaker, "bob@example.com", timezone="America/Los_Angeles")


async def _ok(response: httpx.Response, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


async def _custom_exercise(api: httpx.AsyncClient, name: str) -> int:
    body = {"name": name, "primary_muscle": "chest", "equipment": "dumbbell"}
    created = await _ok(await api.post("/v1/training/exercises", json=body), 201)
    return int(created["id"])


async def _goals_of(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> list[Goal]:
    async with sessionmaker() as session:
        rows = await session.scalars(select(Goal).where(Goal.user_id == user_id).order_by(Goal.id))
        return list(rows)


async def test_a_goal_is_created_read_listed_changed_and_deleted(
    app: FastAPI, clock: FakeClock, alice: Account
) -> None:
    async with signed_in(app, alice) as api:
        goal = await _ok(
            await api.post(
                GOALS, json={"kind": "weight", "target": 78.5, "target_date": "2026-12-31"}
            ),
            201,
        )
        assert goal == {
            "id": goal["id"],
            "kind": "weight",
            "unit": "kg",
            "target": 78.5,
            "target_date": "2026-12-31",
            "exercise_id": None,
            "active": True,
            "created_at": "2026-10-01T08:00:00Z",
            "updated_at": "2026-10-01T08:00:00Z",
        }
        path = f"{GOALS}/{goal['id']}"
        assert await _ok(await api.get(path)) == goal
        running = await _ok(await api.post(GOALS, json={"kind": "running_km", "target": 30}), 201)
        assert (running["unit"], running["target_date"]) == ("km", None)
        listed = await _ok(await api.get(GOALS))
        assert [g["id"] for g in listed["items"]] == [goal["id"], running["id"]]

        clock.advance(timedelta(days=3))
        changed = await _ok(
            await api.patch(path, json={"target": 77.25, "target_date": None, "active": False})
        )
        assert changed == {
            **goal,
            "target": 77.25,
            "target_date": None,
            "active": False,
            "updated_at": "2026-10-04T08:00:00Z",
        }
        assert await _ok(await api.get(path)) == changed
        # Only the fields sent change.
        dated = await _ok(await api.patch(path, json={"target_date": "2027-01-31"}))
        assert (dated["target"], dated["target_date"], dated["active"]) == (
            77.25,
            "2027-01-31",
            False,
        )
        kept = await _ok(await api.patch(path, json={"active": True}))
        assert (kept["target"], kept["target_date"], kept["active"]) == (77.25, "2027-01-31", True)

        deleted = await api.delete(path)
        assert deleted.status_code == 204
        assert (await api.get(path)).status_code == 404
        assert (await api.delete(path)).status_code == 404
        listed = await _ok(await api.get(GOALS))
        assert [g["id"] for g in listed["items"]] == [running["id"]]


async def test_another_user_s_goal_answers_as_one_that_does_not_exist(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    async with signed_in(app, alice) as as_alice:
        goal = await _ok(await as_alice.post(GOALS, json={"kind": "weight", "target": 70}), 201)
    async with signed_in(app, bob) as as_bob:
        for method, body in (("GET", None), ("PATCH", {"active": False}), ("DELETE", None)):
            theirs = await as_bob.request(method, f"{GOALS}/{goal['id']}", json=body)
            missing = await as_bob.request(method, f"{GOALS}/{MISSING}", json=body)
            assert theirs.status_code == 404, (method, theirs.text)
            assert (theirs.status_code, theirs.json()) == (missing.status_code, missing.json())
            assert theirs.json() == {"detail": "goal not found"}
        # A target over the limit of the kind Bob cannot see is still only "not found".
        over = await as_bob.patch(f"{GOALS}/{goal['id']}", json={"target": 600})
        assert over.status_code == 404, over.text
        assert (await _ok(await as_bob.get(GOALS)))["items"] == []
        # Bob's own weight goal is his: Alice's active one does not stop it.
        mine = await _ok(await as_bob.post(GOALS, json={"kind": "weight", "target": 90}), 201)
    async with signed_in(app, alice) as as_alice:
        assert await _ok(await as_alice.get(f"{GOALS}/{goal['id']}")) == goal
        assert [g["id"] for g in (await _ok(await as_alice.get(GOALS)))["items"]] == [goal["id"]]
        assert (await as_alice.get(f"{GOALS}/{mine['id']}")).status_code == 404
    assert [(g.id, g.active) for g in await _goals_of(sessionmaker, alice.id)] == [
        (goal["id"], True)
    ]


async def test_an_e1rm_goal_names_a_built_in_exercise_or_one_of_mine(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    bench = await builtin_id(sessionmaker, "bench-press")
    async with signed_in(app, alice) as as_alice:
        alice_press = await _custom_exercise(as_alice, "Alice press")
        own = await _ok(
            await as_alice.post(
                GOALS, json={"kind": "e1rm", "target": 60, "exercise_id": alice_press}
            ),
            201,
        )
        assert (own["exercise_id"], own["unit"]) == (alice_press, "kg")
    async with signed_in(app, bob) as as_bob:
        for exercise_id in (alice_press, MISSING):
            refused = await as_bob.post(
                GOALS, json={"kind": "e1rm", "target": 60, "exercise_id": exercise_id}
            )
            assert refused.status_code == 400, (exercise_id, refused.text)
            assert refused.json() == {"detail": "exercise not found"}
        built_in = await _ok(
            await as_bob.post(GOALS, json={"kind": "e1rm", "target": 100, "exercise_id": bench}),
            201,
        )
        assert built_in["exercise_id"] == bench
    assert [g.exercise_id for g in await _goals_of(sessionmaker, bob.id)] == [bench]


async def test_one_active_goal_per_kind(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    async with signed_in(app, bob) as as_bob:
        await _ok(await as_bob.post(GOALS, json={"kind": "weight", "target": 90}), 201)
    async with signed_in(app, alice) as api:
        first = await _ok(await api.post(GOALS, json={"kind": "weight", "target": 70}), 201)
        second = await api.post(GOALS, json={"kind": "weight", "target": 68})
        assert second.status_code == 409, second.text
        assert second.json() == {"detail": "an active goal of this kind exists"}
        # Another kind is another goal.
        await _ok(await api.post(GOALS, json={"kind": "body_fat_pct", "target": 18}), 201)
        await _ok(await api.patch(f"{GOALS}/{first['id']}", json={"active": False}))
        replacement = await _ok(await api.post(GOALS, json={"kind": "weight", "target": 68}), 201)
        again = await api.patch(f"{GOALS}/{first['id']}", json={"active": True})
        assert again.status_code == 409, again.text
        assert again.json() == {"detail": "an active goal of this kind exists"}
        assert (await _ok(await api.get(f"{GOALS}/{first['id']}")))["active"] is False
        active = await _ok(await api.get(GOALS, params={"active": "true"}))
        assert [(g["kind"], g["target"]) for g in active["items"]] == [
            ("body_fat_pct", 18.0),
            ("weight", 68.0),
        ]
        inactive = await _ok(await api.get(GOALS, params={"active": "false"}))
        assert [g["id"] for g in inactive["items"]] == [first["id"]]
        # Once the replacement is deleted, the first one may be active again.
        assert (await api.delete(f"{GOALS}/{replacement['id']}")).status_code == 204
        back = await _ok(await api.patch(f"{GOALS}/{first['id']}", json={"active": True}))
        assert back["active"] is True
    assert [g.target for g in await _goals_of(sessionmaker, bob.id)] == [90]


async def test_one_active_e1rm_goal_per_exercise(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    bench = await builtin_id(sessionmaker, "bench-press")
    squat = await builtin_id(sessionmaker, "back-squat")
    async with signed_in(app, alice) as api:
        first = await _ok(
            await api.post(GOALS, json={"kind": "e1rm", "target": 100, "exercise_id": bench}), 201
        )
        same = await api.post(GOALS, json={"kind": "e1rm", "target": 110, "exercise_id": bench})
        assert same.status_code == 409, same.text
        assert same.json() == {"detail": "an active goal of this kind exists"}
        # Another exercise is another goal, and so is another kind beside them.
        await _ok(
            await api.post(GOALS, json={"kind": "e1rm", "target": 140, "exercise_id": squat}), 201
        )
        await _ok(await api.post(GOALS, json={"kind": "weekly_volume", "target": 20000}), 201)
        await _ok(await api.patch(f"{GOALS}/{first['id']}", json={"active": False}))
        await _ok(
            await api.post(GOALS, json={"kind": "e1rm", "target": 110, "exercise_id": bench}), 201
        )
        again = await api.patch(f"{GOALS}/{first['id']}", json={"active": True})
        assert again.status_code == 409, again.text
    goals = await _goals_of(sessionmaker, alice.id)
    assert [(g.exercise_id, g.target, g.active) for g in goals if g.kind == "e1rm"] == [
        (bench, 100, False),
        (squat, 140, True),
        (bench, 110, True),
    ]


@pytest.mark.parametrize(
    "body",
    [
        {"target": None},
        {"active": None},
        {"target": 600},  # a weight goal's target is below 500
        {"kind": "body_fat_pct"},
        {"exercise_id": 1},
        {"target": 0},
    ],
    ids=["null target", "null active", "over the kind's limit", "kind", "exercise", "zero"],
)
async def test_a_patch_refuses_what_a_goal_cannot_become(
    app: FastAPI, alice: Account, body: dict[str, Any]
) -> None:
    async with signed_in(app, alice) as api:
        goal = await _ok(await api.post(GOALS, json={"kind": "weight", "target": 70}), 201)
        refused = await api.patch(f"{GOALS}/{goal['id']}", json=body)
        assert refused.status_code == 422, refused.text
        assert await _ok(await api.get(f"{GOALS}/{goal['id']}")) == goal


async def test_a_patch_s_target_is_checked_against_the_goal_s_own_kind(
    app: FastAPI, alice: Account
) -> None:
    async with signed_in(app, alice) as api:
        fat = await _ok(await api.post(GOALS, json={"kind": "body_fat_pct", "target": 20}), 201)
        volume = await _ok(
            await api.post(GOALS, json={"kind": "weekly_volume", "target": 20000}), 201
        )
        over = await api.patch(f"{GOALS}/{fat['id']}", json={"target": 100})
        assert over.status_code == 422, over.text
        assert over.json()["detail"][0]["loc"] == ["body", "target"]
        assert (await _ok(await api.patch(f"{GOALS}/{fat['id']}", json={"target": 99.99})))[
            "target"
        ] == 99.99
        # 600 is over a weight's limit, not over a weekly volume's.
        raised = await _ok(await api.patch(f"{GOALS}/{volume['id']}", json={"target": 600}))
        assert raised["target"] == 600.0


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "e1rm", "target": 100},
        {"kind": "weight", "target": 70, "exercise_id": 1},
        {"kind": "body_fat_pct", "target": 100},
        {"kind": "weight", "target": 70, "active": False},
    ],
    ids=["e1rm without exercise", "weight with exercise", "over the limit", "active"],
)
async def test_a_create_refuses_a_goal_that_cannot_be(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, body: Any
) -> None:
    async with signed_in(app, alice) as api:
        refused = await api.post(GOALS, json=body)
    assert refused.status_code == 422, refused.text
    assert await _goals_of(sessionmaker, alice.id) == []
