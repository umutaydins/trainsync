"""P8.2, ADR 0035: no user can read or write another user's rows.

User A creates one of everything; user B then calls every user-owned route of the OpenAPI
document with A's ids and gets 404, and B's lists never show A's rows. The routes are walked
from the spec, so a new route with a path parameter fails here until it is classified.
"""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import TEST_FERNET_KEY
from tests.support.accounts import Account, create_user, signed_in
from tests.support.apple_health import MINE, TOKEN, new_token, rows_of, send
from tests.support.factories import create_athlete, strava_activity
from tests.support.health_imports import add_import
from tests.support.hevy_connections import connect_hevy, connection_of, key_of
from tests.support.hevy_links import link_template, links_of
from tests.support.hevy_workouts import hevy_workout_json, store_hevy_workout
from tests.support.llm import FakeAnthropic, says
from tests.support.proposals import (
    add_nutrition_proposal,
    add_proposal,
    protein_target,
    sets_change,
    volume_reason,
)
from trainsync.core.crypto import TokenCipher
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.activities.repository import ActivityRepository
from trainsync.modules.body.models import TotalKind, TotalSource
from trainsync.modules.body.totals import DailyTotalRepository, DayTotal
from trainsync.modules.hevy.models import LinkOrigin

CIPHER = TokenCipher(SecretStr(TEST_FERNET_KEY))
ALICE_HEVY_KEY = "alice-hevy-key"
HEVY_TEMPLATE = "79D0BB3A"  # Bench Press (Barbell), in the built-in map
DAY = "2026-10-18"
STARTED = datetime(2026, 10, 18, 17, 0, tzinfo=UTC)
PROFILE = {
    "sex": "female",
    "birth_year": 1990,
    "height_cm": 168,
    "activity_baseline": "light",
    "kcal_target": 2100,
}

# Routes with path parameters that are not about user data, and why.
NOT_USER_DATA = {
    "/auth/strava/callback": "the signed state names the user",
    "/v1/admin/invites/{invite_id}": "owner only (403 for users, tested in test_accounts)",
    "/v1/admin/users/{user_id}/reset-link": "owner only (403 for users)",
    "/v1/telegram/chats/{chat_id}": "service key only",
    "/v1/telegram/chats/{chat_id}/link": "service key only",
    # P9.3: the import's own token alone opens these two, a session never (401):
    # test_health_import_token_scope.py.
    "/v1/health/imports/{import_id}": "the import's token only",
    "/v1/health/imports/{import_id}/pieces/{offset}": "the import's token only",
}
# Routes that answer `501 not built yet` to everybody until their part of a task builds them: walked
# all the same, so that the part that builds one finds it here (P9.3, part 2).
NOT_BUILT = {
    ("GET", "/v1/me/apple-health/imports/{import_id}"),
    ("DELETE", "/v1/me/apple-health/imports/{import_id}"),
    ("POST", "/v1/me/apple-health/imports/{import_id}/token"),
}
# PUTs keyed by a client id or a day create the caller's own row: B gets their own, A's is
# untouched (checked below).
CREATES_OWN = {
    ("PUT", "/v1/training/workouts/{client_id}"),
    ("PUT", "/v1/checkins/{day}"),
    ("PUT", "/v1/training/body-metrics/{day}"),
}


@dataclass
class Owned:
    """Ids of what user A created."""

    program_id: int
    workout_id: int
    workout_client_id: str
    set_client_id: str
    exercise_id: int
    bench_id: int  # built-in: B can use it too
    food_id: int
    log_client_id: str
    activity_id: int
    session_id: int
    measurement_id: int
    goal_id: int  # an `e1rm` goal on A's own exercise
    proposal_id: int  # pending, for A's active program
    nutrition_proposal_id: int  # pending, of a protein target (P9.6)
    import_id: int  # an upload of an Apple Health export (P9.3)


@pytest.fixture
def settings(integration_settings: Settings) -> Settings:
    # Hevy on, so `/v1/me/hevy` answers (P9.12); its address points nowhere, nothing calls it.
    # Drafts and explanations on (P9.7): switched off, they answer 404 to everybody.
    return integration_settings.model_copy(
        update={
            "hevy_enabled": True,
            "hevy_api_base_url": "http://hevy.invalid",
            "proposals_llm_enabled": True,
            "anthropic_api_key": SecretStr("sk-test"),
        }
    )


@pytest.fixture
def model() -> FakeAnthropic:
    """In place of Anthropic (P9.7), with a text that names no number."""
    return FakeAnthropic(says("One set more."))


@pytest.fixture
async def app(settings: Settings, model: FakeAnthropic) -> AsyncIterator[FastAPI]:
    app = create_app(settings)
    async with LifespanManager(app):
        app.state.llm = model.model(settings)
        yield app


async def _ok(response: httpx.Response, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


async def _create_everything(
    api: httpx.AsyncClient, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> Owned:
    bench = (await api.get("/v1/training/exercises", params={"q": "bench-press"})).json()
    bench_id = next(e["id"] for e in bench["items"] if e["slug"] == "bench-press")
    custom = await _ok(
        await api.post(
            "/v1/training/exercises",
            json={"name": "Alice press", "primary_muscle": "chest", "equipment": "dumbbell"},
        ),
        201,
    )
    planned = {"exercise_id": bench_id, "sets": 3, "rep_min": 5, "rep_max": 5}
    program_days = [{"name": "Day 1", "exercises": [{**planned, "rest_seconds": 90}]}]
    program = await _ok(
        await api.post(
            "/v1/training/programs",
            json={
                "name": "A's plan",
                "goal": "strength",
                "days": program_days,
            },
        ),
        201,
    )
    # P9.4: edited once, so A's program has versions 1 and 2.
    edited = {"name": "A's plan", "goal": "strength", "weeks": 10, "days": program_days}
    await _ok(await api.put(f"/v1/training/programs/{program['id']}", json=edited))
    await _ok(await api.post(f"/v1/training/programs/{program['id']}/activate"))
    workout_client = str(uuid.uuid4())
    workout = await _ok(
        await api.put(
            f"/v1/training/workouts/{workout_client}", json={"started_at": STARTED.isoformat()}
        ),
        201,
    )
    set_client = str(uuid.uuid4())
    await _ok(
        await api.put(
            f"/v1/training/workouts/{workout['id']}/sets/{set_client}",
            json={
                "exercise_id": bench_id,
                "set_index": 0,
                "reps": 5,
                "weight_kg": "80",
                "completed_at": (STARTED + timedelta(minutes=5)).isoformat(),
            },
        ),
        201,
    )
    await _ok(await api.put(f"/v1/checkins/{DAY}", json={"status": "rest"}), 201)
    await _ok(await api.put(f"/v1/training/body-metrics/{DAY}", json={"weight_kg": 64.0}))
    measurement = await _ok(
        await api.put(
            "/v1/body/measurements",
            json={"kind": "weight", "value": 64.2, "measured_at": f"{DAY}T07:00:00Z"},
        ),
        201,
    )
    async with sessionmaker.begin() as session:  # P9.2: what her phone sent
        await DailyTotalRepository(session, alice.id).put(
            [DayTotal(TotalKind.STEPS, STARTED.date(), Decimal(8214))],
            TotalSource.APPLE_HEALTH,
            STARTED,
        )
    goal = await _ok(
        await api.post(
            "/v1/goals", json={"kind": "e1rm", "target": 60, "exercise_id": custom["id"]}
        ),
        201,
    )
    food = await _ok(
        await api.post("/v1/nutrition/foods", json={"name": "Alice's granola", "kcal_100g": 450}),
        201,
    )
    log_client = str(uuid.uuid4())
    await _ok(
        await api.put(
            f"/v1/nutrition/log/{log_client}",
            json={"date": DAY, "meal": "breakfast", "food_id": food["id"], "grams": 60},
        ),
        201,
    )
    await _ok(await api.put("/v1/nutrition/profile", json=PROFILE))
    athlete = await create_athlete(sessionmaker, 3001, user_id=alice.id)
    async with sessionmaker.begin() as session:
        await ActivityRepository(session).upsert_many(athlete, [strava_activity(777)])
    await connect_hevy(sessionmaker, CIPHER, alice.id, hevy_user_id="hevy-of-a", key=ALICE_HEVY_KEY)
    await link_template(
        sessionmaker, alice.id, HEVY_TEMPLATE, origin=LinkOrigin.BUILTIN, exercise_id=bench_id
    )
    # P9.14: an imported workout, with skipped sets.
    await store_hevy_workout(
        sessionmaker,
        alice.id,
        hevy_workout_json("6a5b4c3d-0000-4000-8000-00000000000a", template_id=HEVY_TEMPLATE),
        skipped={"untracked": 1},
    )
    # P9.5: one more set of the bench press, proposed for the program's version 2.
    proposal_id = await add_proposal(
        sessionmaker,
        alice.id,
        program["id"],
        [sets_change(bench_id, 3, 4)],
        [volume_reason()],
        base_version=2,
    )
    # P9.6: a protein target, where A has none.
    nutrition = await add_nutrition_proposal(sessionmaker, alice.id, [protein_target(None)])
    # P9.3: an upload, written straight into the table while no route opens one.
    import_id, _ = await add_import(sessionmaker, alice.id, STARTED)
    sessions = await _ok(await api.get("/v1/me/sessions"))
    return Owned(
        program_id=program["id"],
        workout_id=workout["id"],
        workout_client_id=workout_client,
        set_client_id=set_client,
        exercise_id=custom["id"],
        bench_id=bench_id,
        food_id=food["id"],
        log_client_id=log_client,
        activity_id=777,
        session_id=sessions["items"][0]["id"],
        measurement_id=measurement["id"],
        goal_id=goal["id"],
        proposal_id=proposal_id,
        nutrition_proposal_id=nutrition,
        import_id=import_id,
    )


def _path_values(owned: Owned, method: str, path: str) -> dict[str, object]:
    client_id = owned.set_client_id if "/sets/" in path else owned.workout_client_id
    if path.startswith("/v1/nutrition/log/"):
        client_id = owned.log_client_id
    return {
        "program_id": owned.program_id,
        "workout_id": owned.workout_id,
        "client_id": client_id,
        "exercise_id": owned.exercise_id,
        "food_id": owned.food_id,
        "strava_activity_id": owned.activity_id,
        "session_id": owned.session_id,
        "day": DAY,
        "template_id": HEVY_TEMPLATE,
        "measurement_id": owned.measurement_id,
        "goal_id": owned.goal_id,
        "proposal_id": owned.proposal_id,
        "import_id": owned.import_id,
    }


def _body(method: str, path: str, owned: Owned) -> dict[str, Any] | None:
    if method not in ("POST", "PUT", "PATCH"):
        return None
    if path.endswith("/sets/{client_id}"):
        return {
            "exercise_id": owned.bench_id,
            "set_index": 0,
            "reps": 5,
            "weight_kg": "1",
            "completed_at": STARTED.isoformat(),
        }
    if path == "/v1/training/programs/{program_id}":
        planned = {"exercise_id": owned.bench_id, "sets": 1, "rep_min": 5, "rep_max": 5}
        day = {"name": "x", "exercises": [{**planned, "rest_seconds": 60}]}
        return {"name": "x", "goal": "strength", "days": [day]}
    if path == "/v1/training/workouts/{client_id}":
        return {"started_at": STARTED.isoformat()}
    if path == "/v1/checkins/{day}":
        return {"status": "skipped"}
    if path == "/v1/training/body-metrics/{day}":
        return {"weight_kg": 90.0}
    if path == "/v1/nutrition/log/{client_id}":  # B may not log A's private food: 404
        return {"date": DAY, "meal": "lunch", "food_id": owned.food_id, "grams": 10}
    if path == "/v1/training/workouts/{workout_id}/finish":
        return {"ended_at": STARTED.isoformat()}
    if path == "/v1/me/hevy/exercises/{template_id}":  # B has no connection: 404
        return {"exercise_id": owned.bench_id}
    if path == "/v1/goals/{goal_id}":  # a valid change, so the answer is the 404, not a 422
        return {"active": False}
    if path == "/v1/training/programs/{program_id}/revert":  # A's version 1 exists (P9.4)
        return {"version": 1}
    if path == "/v1/proposals/{proposal_id}/reject":  # P9.5; approve takes the empty body below
        return {"note": "x"}
    return {"name": "stolen"} if method == "PATCH" else {}


def _params(path: str) -> dict[str, Any] | None:
    """Required query parameters, so that the answer is the 404, not a 422."""
    if path == "/v1/training/programs/{program_id}/diff":  # versions A's program has (P9.4)
        return {"from": 1, "to": 1}
    return None


def _user_routes(spec: dict[str, Any]) -> list[tuple[str, str]]:
    routes = []
    for path, operations in spec["paths"].items():
        if "{" not in path or path in NOT_USER_DATA:
            continue
        routes.extend((method.upper(), path) for method in operations)
    return sorted(routes)


async def test_user_b_gets_404_on_every_one_of_user_a_s_ids(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], model: FakeAnthropic
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    async with signed_in(app, alice) as as_alice:
        owned = await _create_everything(as_alice, sessionmaker, alice)
    routes = _user_routes(app.openapi())
    assert len(routes) >= 20  # the walk really covers the API
    assert set(routes) >= NOT_BUILT
    async with signed_in(app, bob) as as_bob:
        # P9.6: each route of a proposal once more, with the id of the other kind.
        targets = replace(owned, proposal_id=owned.nutrition_proposal_id)
        walk = [(owned, *route) for route in routes]
        walk += [(targets, *route) for route in routes if "{proposal_id}" in route[1]]
        assert len(walk) == len(routes) + 4
        for ids, method, template in walk:
            values = _path_values(ids, method, template)
            path = template.format(**values)
            response = await as_bob.request(
                method, path, json=_body(method, template, owned), params=_params(template)
            )
            if (method, template) in CREATES_OWN:
                assert response.status_code in (200, 201), (method, path, response.text)
                continue
            if (method, template) in NOT_BUILT:
                assert response.status_code == 501, (method, path, response.text)
                continue
            assert response.status_code == 404, (method, path, response.status_code, response.text)

    async with signed_in(app, alice) as as_alice:  # A's rows are all still A's and unchanged
        # P9.4: B could neither edit nor revert A's program: versions 1 and 2, as A made them.
        program_url = f"/v1/training/programs/{owned.program_id}"
        versions = await _ok(await as_alice.get(f"{program_url}/versions"))
        assert (versions["current_version"], [v["version"] for v in versions["items"]]) == (
            2,
            [2, 1],
        )
        program = await _ok(await as_alice.get(program_url))
        assert (program["name"], program["weeks"], program["version"]) == ("A's plan", 10, 2)
        workout = await _ok(await as_alice.get(f"/v1/training/workouts/{owned.workout_id}"))
        assert [s["client_id"] for s in workout["sets"]] == [owned.set_client_id]
        assert (await _ok(await as_alice.get(f"/v1/checkins/{DAY}")))["status"] == "rest"
        log = await _ok(await as_alice.get("/v1/nutrition/log", params={"date": DAY}))
        assert [e["client_id"] for e in log["entries"]] == [owned.log_client_id]
        assert (await _ok(await as_alice.get("/v1/nutrition/profile")))["birth_year"] == 1990
        food = await _ok(await as_alice.get("/v1/nutrition/foods", params={"q": "granola"}))
        assert [f["name"] for f in food["items"]] == ["Alice's granola"]
        assert (await as_alice.get("/v1/me")).status_code == 200  # B could not end A's session
        # P9.1: B's weight of the same day is B's own day entry, and B could not delete A's
        # sample: A's day entry (12:00, the day's latest) and sample (07:00) stay.
        weights = await _ok(await as_alice.get("/v1/training/body-metrics"))
        assert weights["items"] == [{"date": DAY, "weight_kg": 64.0}]
        samples = await _ok(await as_alice.get("/v1/body/measurements"))
        assert [m["value"] for m in samples["items"]] == [64.0, 64.2]
        assert samples["items"][1]["id"] == owned.measurement_id
        # B could neither change nor delete A's goal.
        goal = await _ok(await as_alice.get(f"/v1/goals/{owned.goal_id}"))
        assert (goal["exercise_id"], goal["target"], goal["active"]) == (
            owned.exercise_id,
            60.0,
            True,
        )
        # P9.5: B could neither approve nor reject A's proposal.
        proposal = await _ok(await as_alice.get(f"/v1/proposals/{owned.proposal_id}"))
        assert (proposal["status"], proposal["stale"], proposal["note"]) == ("pending", False, None)
        assert [c["change"] for c in proposal["changes"]] == [
            sets_change(owned.bench_id, 3, 4)["change"]
        ]
        # P9.7: nothing of hers was sent to the model for B, and to her both are explained: the
        # 404 above is about whose they are.
        assert model.requests == []
        for proposal_id, source in (
            (owned.proposal_id, "llm"),
            (owned.nutrition_proposal_id, "rules"),
        ):
            explained = await _ok(await as_alice.post(f"/v1/proposals/{proposal_id}/explanation"))
            assert explained["source"] == source
        # P9.6: nor the one of her protein, which stays as it was.
        proposal = await _ok(await as_alice.get(f"/v1/proposals/{owned.nutrition_proposal_id}"))
        assert (proposal["status"], proposal["note"]) == ("pending", None)
        profile = await _ok(await as_alice.get("/v1/nutrition/profile"))
        assert (profile["kcal_target"], profile["protein_target_g"]) == (2100, None)
    link = (await links_of(sessionmaker, alice.id))[HEVY_TEMPLATE]
    assert (link["origin"], link["exercise_id"]) == ("builtin", owned.bench_id)


async def test_lists_never_show_another_user_s_rows(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    async with signed_in(app, alice) as as_alice:
        owned = await _create_everything(as_alice, sessionmaker, alice)
        mine = await _ok(await as_alice.get("/v1/sync/status"))
        assert (mine["hevy"]["workouts"], mine["hevy"]["skipped_sets"]) == (1, {"untracked": 1})
        # P9.2: her steps are there, so Bob's empty days below are about whose they are.
        steps = {"kind": "steps", "to": DAY}
        totals = await _ok(await as_alice.get("/v1/body/daily-totals", params=steps))
        assert totals["days"] == [{"date": DAY, "value": 8214.0}]
    async with signed_in(app, bob) as as_bob:
        totals = await _ok(await as_bob.get("/v1/body/daily-totals", params=steps))
        assert totals["days"] == []
        empty_lists = {
            "/v1/training/programs": "items",
            "/v1/training/workouts": "items",
            "/v1/training/body-metrics": "items",
            "/v1/training/prs": "items",
            "/v1/activities": "items",
            "/v1/checkins": "items",
            "/v1/body/measurements": "items",  # P9.1
            "/v1/goals": "items",  # P9.1
            "/v1/proposals": "items",  # P9.5
        }
        for path, key in empty_lists.items():
            params = {"from": "2026-10-01", "to": "2026-10-31"} if "checkins" in path else None
            body = await _ok(await as_bob.get(path, params=params))
            assert body[key] == [], (path, body)
        foods = await _ok(await as_bob.get("/v1/nutrition/foods", params={"q": "granola"}))
        assert foods["items"] == []
        custom = await _ok(await as_bob.get("/v1/training/exercises", params={"q": "alice"}))
        assert custom["items"] == []
        log = await _ok(await as_bob.get("/v1/nutrition/log", params={"date": DAY}))
        assert log["entries"] == []
        assert (await as_bob.get("/v1/nutrition/profile")).status_code == 404
        assert (await as_bob.get("/v1/training/programs/active")).status_code == 404
        day = await _ok(await as_bob.get("/v1/nutrition/summary", params={"date": DAY}))
        assert day["entry_count"] == 0
        status = await _ok(await as_bob.get("/v1/sync/status"))
        assert status["athletes"] == []
        assert status["hevy"] is None  # P9.14: bob has no Hevy connection, alice has
        stats = await _ok(
            await as_bob.get("/v1/stats/summary", params={"from": "2026-01-01", "to": DAY})
        )
        assert stats["totals"]["count"] == 0
        await _nothing_of_alice_in_the_stats(as_bob)
        trend = await _ok(
            await as_bob.get("/v1/body/trend", params={"from": "2026-10-01", "to": "2026-10-31"})
        )
        assert (trend["points"], trend["latest"], trend["lean_mass"]) == ([], None, [])
        # P9.1: B cannot set a goal on A's custom exercise: it is not B's to see.
        stolen = await as_bob.post(
            "/v1/goals", json={"kind": "e1rm", "target": 60, "exercise_id": owned.exercise_id}
        )
        assert (stolen.status_code, stolen.json()) == (400, {"detail": "exercise not found"})


async def _nothing_of_alice_in_the_stats(as_bob: httpx.AsyncClient) -> None:
    """P8.10: every /v1/stats view of B is empty, whatever period or filter B asks for."""
    summary = await _ok(await as_bob.get("/v1/stats/summary", params={"period": "all"}))
    assert summary["endurance"]["totals"]["count"]["value"] == 0
    assert summary["strength"]["sessions"]["value"] == 0
    assert summary["strength"]["by_exercise"] == []
    assert summary["strength"]["adherence"] is None
    assert summary["nutrition"]["logged_days"]["value"] == 0
    assert summary["body"]["first_kg"] is None
    assert summary["consistency"]["active_days"]["value"] == 0
    for metric in ("sessions", "tonnage_kg", "distance_m", "kcal", "weight_kg"):
        series = await _ok(
            await as_bob.get("/v1/stats/series", params={"metric": metric, "period": "year"})
        )
        assert {p["value"] for p in series["points"]} <= {0, None}, metric
    heatmap = await _ok(await as_bob.get("/v1/stats/heatmap", params={"year": 2026}))
    assert {(d["sessions"], d["checkin"]) for d in heatmap["days"]} == {(0, None)}
    prs = await _ok(await as_bob.get("/v1/stats/prs"))
    assert prs["records"] == []


async def test_user_b_cannot_see_or_remove_user_a_s_hevy_connection(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    """P9.12: `/v1/me/hevy` has no path parameter, so the walk above does not reach it."""
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    async with signed_in(app, alice) as as_alice:
        await _create_everything(as_alice, sessionmaker, alice)
    stored = await key_of(sessionmaker, alice.id)
    async with signed_in(app, bob) as as_bob:
        for method, path in (
            ("GET", "/v1/me/hevy"),
            ("DELETE", "/v1/me/hevy"),
            ("GET", "/v1/me/hevy/exercises"),  # P9.13: no path parameter either
        ):
            response = await as_bob.request(method, path)
            assert (response.status_code, response.json()) == (
                404,
                {"detail": "hevy_not_connected"},
            ), (method, path)
        # P9.17: the switch needs a body, so it is sent with one.
        switched = await as_bob.patch("/v1/me/hevy", json={"push_routines": True})
        assert (switched.status_code, switched.json()) == (404, {"detail": "hevy_not_connected"})
    connection = await connection_of(sessionmaker, alice.id)
    assert connection is not None
    assert connection.status == "active"
    assert connection.push_routines is False
    assert stored is not None
    assert await key_of(sessionmaker, alice.id) == stored
    assert CIPHER.decrypt(stored) == ALICE_HEVY_KEY
    async with signed_in(app, alice) as as_alice:
        mine = await _ok(await as_alice.get("/v1/me/hevy"))
    assert (mine["username"], mine["status"]) == (f"lifter_{alice.id}", "active")


async def test_user_b_cannot_see_replace_or_remove_user_a_s_health_token(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    """P9.2: `/v1/me/apple-health` has no path parameter, so the walk above does not reach it."""
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    authorization = await new_token(app, alice)
    lines = [f"weight | 64.2 | kg | {DAY}T07:00:00Z | Scale", f"steps | 8214 | count | {DAY}"]
    await _ok(await send(app, authorization, *lines))
    hers = await rows_of(sessionmaker, alice)
    assert hers.token is not None
    assert hers.token.last_data_at is not None
    async with signed_in(app, bob) as as_bob:
        seen = await _ok(await as_bob.get(MINE))
        assert (seen["token_set"], seen["token_created_at"], seen["last_data_at"]) == (
            False,
            None,
            None,
        )
        his = (await _ok(await as_bob.post(TOKEN), 201))["authorization"]
        assert (await _ok(await send(app, his, *lines)))["inserted"] == 2  # the same, as his own
        assert (await as_bob.delete(TOKEN)).status_code == 204
    assert await rows_of(sessionmaker, alice) == hers
    assert (await _ok(await send(app, authorization, *lines)))["duplicate"] == 2


async def test_the_same_client_ids_and_days_are_independent_per_user(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    """ADR 0035: per-user unique keys; a retried PUT never lands in someone else's row."""
    alice = await create_user(sessionmaker, "alice@example.com")
    bob = await create_user(sessionmaker, "bob@example.com")
    client_id = str(uuid.uuid4())
    started = {"started_at": STARTED.isoformat()}
    async with signed_in(app, alice) as as_alice:
        mine = await _ok(
            await as_alice.put(f"/v1/training/workouts/{client_id}", json=started), 201
        )
        await _ok(await as_alice.put(f"/v1/checkins/{DAY}", json={"status": "done"}), 201)
    async with signed_in(app, bob) as as_bob:
        theirs = await _ok(
            await as_bob.put(f"/v1/training/workouts/{client_id}", json=started), 201
        )
        await _ok(await as_bob.put(f"/v1/checkins/{DAY}", json={"status": "sick_or_injured"}), 201)
    assert mine["id"] != theirs["id"]
    async with signed_in(app, alice) as as_alice:
        assert (await _ok(await as_alice.get(f"/v1/checkins/{DAY}")))["status"] == "done"
