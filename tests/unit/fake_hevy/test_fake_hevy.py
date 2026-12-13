"""fake_hevy imitates the parts of the Hevy API trainsync uses (P9.11, spec item 8)."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from fake_hevy.config import FakeHevyConfig
from fake_hevy.seed import BUILTIN_TEMPLATES
from fake_hevy.state import FakeHevyState
from fake_strava.clock import FakeClock

KEY_1 = {"api-key": "fake-hevy-key-1"}
KEY_2 = {"api-key": "fake-hevy-key-2"}


async def all_events(client: httpx.AsyncClient, since: str | None = None) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    page, page_count = 1, 1
    while page <= page_count:
        params: dict[str, str | int] = {"page": page, "pageSize": 10}
        if since is not None:
            params["since"] = since
        response = await client.get("/v1/workouts/events", params=params, headers=KEY_1)
        assert response.status_code == 200
        body = response.json()
        events += body["events"]
        page_count = body["page_count"]
        page += 1
    return events


async def all_body_measurements(
    client: httpx.AsyncClient, headers: dict[str, str] = KEY_1
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    page, page_count = 1, 1
    while page <= page_count:
        params = {"page": page, "pageSize": 10}
        response = await client.get("/v1/body_measurements", params=params, headers=headers)
        assert response.status_code == 200
        body = response.json()
        entries += body["body_measurements"]
        page_count = body["page_count"]
        page += 1
    return entries


def event_time(event: dict[str, Any]) -> datetime:
    stamp = event["workout"]["updated_at"] if event["type"] == "updated" else event["deleted_at"]
    return datetime.fromisoformat(stamp)


async def test_unknown_key_is_401(fake_hevy_client: httpx.AsyncClient) -> None:
    assert (await fake_hevy_client.get("/v1/user/info")).status_code == 401
    wrong = await fake_hevy_client.get("/v1/user/info", headers={"api-key": "not-a-key"})
    assert wrong.status_code == 401
    assert wrong.json() == {"error": "Unauthorized"}
    right = await fake_hevy_client.get("/v1/user/info", headers=KEY_1)
    assert right.status_code == 200
    assert right.json()["data"]["is_pro"] is True


@pytest.mark.parametrize(
    ("path", "maximum"),
    [
        ("/v1/workouts/events", 10),
        ("/v1/routines", 10),
        ("/v1/routine_folders", 10),
        ("/v1/body_measurements", 10),
        ("/v1/exercise_templates", 100),
    ],
)
async def test_page_size_above_the_maximum_is_400(
    path: str, maximum: int, fake_hevy_client: httpx.AsyncClient
) -> None:
    at_max = await fake_hevy_client.get(path, params={"pageSize": maximum}, headers=KEY_1)
    assert at_max.status_code == 200
    above = await fake_hevy_client.get(path, params={"pageSize": maximum + 1}, headers=KEY_1)
    assert above.status_code == 400
    assert "error" in above.json()


async def test_events_are_newest_first_with_updated_and_deleted(
    fake_hevy_client: httpx.AsyncClient, fake_hevy: FakeHevyState
) -> None:
    events = await all_events(fake_hevy_client)
    account = fake_hevy.accounts["fake-hevy-key-1"]
    assert len(events) == len(account.workouts) + len(account.deleted)
    assert {e["type"] for e in events} == {"updated", "deleted"}
    times = [event_time(e) for e in events]
    assert times == sorted(times, reverse=True)

    since = times[4].isoformat().replace("+00:00", "Z")
    recent = await all_events(fake_hevy_client, since)
    assert recent == events[:5]  # `since` is inclusive in the fake


async def test_control_add_edit_delete_show_in_the_feed(
    fake_hevy_client: httpx.AsyncClient, fake_clock: FakeClock
) -> None:
    since = fake_clock.advance(timedelta(hours=1)).isoformat()
    added = await fake_hevy_client.post("/_control/workouts", json={"action": "add"})
    workout_id = added.json()["id"]
    (event,) = await all_events(fake_hevy_client, since)
    assert (event["type"], event["workout"]["id"]) == ("updated", workout_id)

    fake_clock.advance(timedelta(minutes=10))
    await fake_hevy_client.post(
        "/_control/workouts", json={"action": "edit", "id": workout_id, "title": "Renamed"}
    )
    (event,) = await all_events(fake_hevy_client, since)
    assert event["workout"]["title"] == "Renamed"
    assert event_time(event) == fake_clock.now()

    fake_clock.advance(timedelta(minutes=10))
    await fake_hevy_client.post("/_control/workouts", json={"action": "delete", "id": workout_id})
    (event,) = await all_events(fake_hevy_client, since)
    assert event == {
        "type": "deleted",
        "id": workout_id,
        "deleted_at": fake_clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    gone = await fake_hevy_client.get(f"/v1/workouts/{workout_id}", headers=KEY_1)
    assert gone.status_code == 404

    unknown = await fake_hevy_client.post(
        "/_control/workouts", json={"action": "edit", "id": "nope"}
    )
    assert unknown.status_code == 404


async def test_a_control_add_names_the_routine_the_workout_was_started_from(
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    """P9.17: a workout the user starts in the app from a routine carries its `routine_id`; one
    added without it has none."""
    body = {"action": "add", "routine_id": "a-routine-of-account-1"}
    added = await fake_hevy_client.post("/_control/workouts", json=body)
    assert added.status_code == 200, added.text
    assert added.json()["workout"]["routine_id"] == "a-routine-of-account-1"
    workout_id = added.json()["id"]
    fetched = await fake_hevy_client.get(f"/v1/workouts/{workout_id}", headers=KEY_1)
    assert fetched.status_code == 200
    assert fetched.json()["routine_id"] == "a-routine-of-account-1"
    free = await fake_hevy_client.post("/_control/workouts", json={"action": "add"})
    assert free.status_code == 200, free.text
    assert free.json()["workout"]["routine_id"] is None


def test_seed_is_deterministic_and_has_every_set_kind(fake_clock: FakeClock) -> None:
    def seeded(seed: int) -> FakeHevyState:
        return FakeHevyState(FakeHevyConfig(rng_seed=seed), fake_clock)

    def as_json(state: FakeHevyState) -> list[dict[str, Any]]:
        return [w.to_json() for a in state.accounts.values() for w in a.workouts.values()]

    state = seeded(7)
    assert as_json(state) == as_json(seeded(7))
    assert as_json(state) != as_json(seeded(8))

    account = state.accounts["fake-hevy-key-1"]
    exercises = [e for w in account.workouts.values() for e in w.exercises]
    sets = [s for e in exercises for s in e.sets]
    assert {s.type for s in sets} == {"normal", "warmup", "dropset", "failure"}
    assert {e.template.type for e in exercises} == {t.type for t in BUILTIN_TEMPLATES}
    assert any(e.superset_id is not None for e in exercises)
    assert any(e.template.is_custom for e in exercises)
    assert any(s.weight_kg is None and s.reps for s in sets)  # bodyweight
    assert any(s.duration_seconds and s.reps is None for s in sets)  # duration
    assert any(s.distance_meters for s in sets)  # distance
    assert account.deleted
    assert len(account.measurements) > 20
    assert all(w.end_time <= fake_clock.now() for w in account.workouts.values())


async def test_body_measurements_come_in_the_configured_order(
    fake_hevy_client: httpx.AsyncClient, fake_hevy: FakeHevyState
) -> None:
    """The order is the fake's own setting (`FAKE_HEVY_BODY_ORDER`), newest first by default.
    Hevy's order is not known (ADR 0040): a test sets the order it needs (P9.16)."""
    newest = await all_body_measurements(fake_hevy_client)
    dates = [entry["date"] for entry in newest]
    assert len(dates) == len(fake_hevy.accounts["fake-hevy-key-1"].measurements) > 20
    assert dates == sorted(set(dates), reverse=True)

    changed = await fake_hevy_client.post("/_control/config", json={"body_order": "oldest_first"})
    assert (changed.status_code, changed.json()["body_order"]) == (200, "oldest_first")
    oldest = await all_body_measurements(fake_hevy_client)
    assert oldest == newest[::-1]

    refused = await fake_hevy_client.post("/_control/config", json={"body_order": "by_weight"})
    assert refused.status_code == 422
    assert await all_body_measurements(fake_hevy_client) == oldest


async def test_the_control_route_puts_and_deletes_an_entry(
    fake_hevy_client: httpx.AsyncClient,
) -> None:
    """What the user does in the Hevy app (P9.16): a put replaces the entry of its date with the
    values it gives, nulls and a lean mass included; a delete removes the entry; a clear removes
    every entry of the account. The other account keeps its entries throughout."""
    route = "/_control/body_measurements"
    seeded = await all_body_measurements(fake_hevy_client)
    others = await all_body_measurements(fake_hevy_client, KEY_2)
    day = "2026-12-01"  # after every seeded date, so first in the list
    put = {"action": "put", "account": 1, "date": day, "fat_percent": 18.5, "lean_mass_kg": 61.2}
    added = await fake_hevy_client.post(route, json={**put, "weight_kg": None})
    entry = {
        "date": day,
        "weight_kg": None,
        "lean_mass_kg": 61.2,
        "fat_percent": 18.5,
        "waist": None,
    }
    assert added.status_code == 200
    assert added.json() == {"action": "put", "account": 1, "date": day, "body_measurement": entry}
    assert await all_body_measurements(fake_hevy_client) == [entry, *seeded]

    replaced = await fake_hevy_client.post(
        route, json={"action": "put", "account": 1, "date": day, "weight_kg": 80.25}
    )
    assert replaced.status_code == 200
    newer = {
        "date": day,
        "weight_kg": 80.25,
        "lean_mass_kg": None,
        "fat_percent": None,
        "waist": None,
    }
    assert await all_body_measurements(fake_hevy_client) == [newer, *seeded]

    oldest = seeded[-1]["date"]
    delete = {"action": "delete", "account": 1, "date": oldest}
    deleted = await fake_hevy_client.post(route, json=delete)
    assert deleted.status_code == 200
    assert deleted.json() == {**delete, "body_measurement": None}
    assert await all_body_measurements(fake_hevy_client) == [newer, *seeded[:-1]]

    missing = await fake_hevy_client.post(route, json=delete)
    assert (missing.status_code, missing.json()) == (404, {"detail": "unknown date"})
    unknown = await fake_hevy_client.post(route, json={**put, "account": 3})
    assert (unknown.status_code, unknown.json()) == (404, {"detail": "unknown account"})
    for bad in (
        {**put, "action": "edit"},
        {**put, "date": "2026-02-30"},
        {**put, "account": 0},
        {"action": "put", "account": 1, "weight_kg": 80.0},
        {"action": "delete", "account": 1},
    ):
        refused = await fake_hevy_client.post(route, json=bad)
        assert refused.status_code == 422, bad
    assert await all_body_measurements(fake_hevy_client) == [newer, *seeded[:-1]]

    cleared = await fake_hevy_client.post(route, json={"action": "clear", "account": 1})
    assert cleared.status_code == 200
    empty = await fake_hevy_client.get("/v1/body_measurements", headers=KEY_1)
    assert empty.json() == {"page": 1, "page_count": 1, "body_measurements": []}
    assert await all_body_measurements(fake_hevy_client, KEY_2) == others


@pytest.mark.parametrize("fake_hevy_config", [FakeHevyConfig(rate_limit_per_5min=3)])
async def test_429_window_starts_with_the_first_request(
    fake_hevy_client: httpx.AsyncClient, fake_clock: FakeClock
) -> None:
    fake_clock.set(datetime(2026, 10, 17, 12, 3, tzinfo=UTC))
    statuses = [
        (await fake_hevy_client.get("/v1/user/info", headers=KEY_1)).status_code for _ in range(3)
    ]
    assert statuses == [200, 200, 200]
    refused = await fake_hevy_client.get("/v1/user/info", headers=KEY_1)
    assert refused.status_code == 429
    assert refused.content == b""
    assert "retry-after" not in refused.headers

    fake_clock.set(datetime(2026, 10, 17, 12, 5, tzinfo=UTC))  # a clock window would reset here
    assert (await fake_hevy_client.get("/v1/user/info", headers=KEY_1)).status_code == 429
    fake_clock.set(datetime(2026, 10, 17, 12, 8, tzinfo=UTC))  # 5 minutes after the first
    assert (await fake_hevy_client.get("/v1/user/info", headers=KEY_1)).status_code == 200


@pytest.mark.parametrize("fake_hevy_config", [FakeHevyConfig(error_rate=1.0)])
async def test_error_rate_injects_5xx(
    fake_hevy_client: httpx.AsyncClient, fake_hevy: FakeHevyState
) -> None:
    for _ in range(5):
        response = await fake_hevy_client.get("/v1/user/info", headers=KEY_1)
        assert response.status_code in (500, 502, 503)
    stats = (await fake_hevy_client.get("/_control/stats")).json()
    assert sum(stats["requests"]["GET /v1/user/info"].values()) == 5

    await fake_hevy_client.post("/_control/config", json={"error_rate": 0.0})
    assert (await fake_hevy_client.get("/v1/user/info", headers=KEY_1)).status_code == 200


async def test_create_template_routine_and_folder(fake_hevy_client: httpx.AsyncClient) -> None:
    exercise = {
        "title": "Cable Fly",
        "exercise_type": "weight_reps",
        "equipment_category": "machine",
        "muscle_group": "chest",
        "other_muscles": [],
    }
    created = await fake_hevy_client.post(
        "/v1/exercise_templates", json={"exercise": exercise}, headers=KEY_1
    )
    # As Hevy is reported to answer (F13): 200, the new id as bare text, a UUID.
    assert created.status_code == 200
    assert created.headers["content-type"].startswith("text/html")
    template_id = created.text
    assert str(uuid.UUID(template_id)) == template_id
    templates = (await fake_hevy_client.get("/v1/exercise_templates", headers=KEY_1)).json()
    mine = [t for t in templates["exercise_templates"] if t["id"] == template_id]
    assert mine[0]["is_custom"] is True

    folder = await fake_hevy_client.post(
        "/v1/routine_folders", json={"routine_folder": {"title": "trainsync"}}, headers=KEY_1
    )
    assert folder.status_code == 201
    folder_id = folder.json()["id"]

    routine = {
        "title": "Day A",
        "folder_id": folder_id,
        "exercises": [
            {
                "exercise_template_id": template_id,
                "rest_seconds": 90,
                "sets": [{"type": "normal", "weight_kg": 20, "rep_range": {"start": 8, "end": 12}}],
            }
        ],
    }
    created_routine = await fake_hevy_client.post(
        "/v1/routines", json={"routine": routine}, headers=KEY_1
    )
    assert created_routine.status_code == 201
    saved = created_routine.json()["routine"]
    assert (saved["folder_id"], saved["exercises"][0]["title"]) == (folder_id, "Cable Fly")
    assert saved["exercises"][0]["sets"][0]["rep_range"] == {"start": 8, "end": 12}

    routine["title"] = "Day A (new)"
    updated = await fake_hevy_client.put(
        f"/v1/routines/{saved['id']}", json={"routine": routine}, headers=KEY_1
    )
    assert updated.status_code == 200
    assert updated.json()["routine"]["title"] == "Day A (new)"

    routine["exercises"][0]["exercise_template_id"] = "NOT-A-TEMPLATE"  # type: ignore[index]
    refused = await fake_hevy_client.post("/v1/routines", json={"routine": routine}, headers=KEY_1)
    assert refused.status_code == 400
    invalid = await fake_hevy_client.post("/v1/routines", json={"title": "x"}, headers=KEY_1)
    assert invalid.status_code == 400


async def test_rotating_a_key_revokes_the_old_one(
    fake_hevy_client: httpx.AsyncClient, fake_hevy: FakeHevyState
) -> None:
    """What a user does on Hevy's site (P9.12): a new key for the same account."""
    account = (await fake_hevy_client.get("/v1/user/info", headers=KEY_1)).json()["data"]
    rotated = await fake_hevy_client.post("/_control/keys/rotate", json={"account": 1})
    assert rotated.status_code == 200
    new_key = rotated.json()["key"]
    assert rotated.json() == {"account": 1, "key": new_key}
    assert new_key not in {"fake-hevy-key-1", "fake-hevy-key-2"}

    old = await fake_hevy_client.get("/v1/user/info", headers=KEY_1)
    assert (old.status_code, old.json()) == (401, {"error": "Unauthorized"})
    new = await fake_hevy_client.get("/v1/user/info", headers={"api-key": new_key})
    assert new.status_code == 200
    assert new.json()["data"] == account
    other = await fake_hevy_client.get("/v1/user/info", headers=KEY_2)
    assert other.json()["data"]["id"] != account["id"]

    added = await fake_hevy_client.post("/_control/workouts", json={"action": "add", "account": 1})
    assert added.status_code == 200
    assert added.json()["id"] in fake_hevy.accounts[new_key].workouts
    unknown = await fake_hevy_client.post("/_control/keys/rotate", json={"account": 99})
    assert unknown.status_code == 404

    await fake_hevy_client.post("/_control/reset")
    assert (await fake_hevy_client.get("/v1/user/info", headers=KEY_1)).status_code == 200
    gone = await fake_hevy_client.get("/v1/user/info", headers={"api-key": new_key})
    assert gone.status_code == 401


async def test_routine_of_another_account_is_404(
    fake_hevy_client: httpx.AsyncClient, fake_hevy: FakeHevyState
) -> None:
    other_routine = next(iter(fake_hevy.accounts["fake-hevy-key-2"].routines))
    body = {"routine": {"title": "Taken", "exercises": []}}
    response = await fake_hevy_client.put(f"/v1/routines/{other_routine}", json=body, headers=KEY_1)
    assert response.status_code == 404
    own = await fake_hevy_client.put(f"/v1/routines/{other_routine}", json=body, headers=KEY_2)
    assert own.status_code == 200


ROUTINE_BODY = {
    "title": "Day A",
    "folder_id": None,
    "notes": None,
    "exercises": [{"exercise_template_id": "79D0BB3A", "sets": [{"type": "normal", "reps": 5}]}],
}


async def test_per_account_routine_limits_and_another_account(
    fake_hevy_client: httpx.AsyncClient, fake_hevy: FakeHevyState, fake_clock: FakeClock
) -> None:
    """The fake's own limits per account (P9.17; its guess, not Hevy's documented answer): the
    21st update and the 21st folder create in a window answer 429 with an empty body and store
    nothing; another account is not limited; the window ends five minutes after its first write."""
    other = {"api-key": "fake-hevy-key-2"}
    made = await fake_hevy_client.post(
        "/v1/routines", json={"routine": ROUTINE_BODY}, headers=KEY_1
    )
    assert made.status_code == 201
    path = f"/v1/routines/{made.json()['routine']['id']}"
    statuses = [
        (
            await fake_hevy_client.put(path, json={"routine": ROUTINE_BODY}, headers=KEY_1)
        ).status_code
        for _ in range(21)
    ]
    assert statuses == [200] * 20 + [429]
    folders = [
        await fake_hevy_client.post(
            "/v1/routine_folders", json={"routine_folder": {"title": f"F{n}"}}, headers=KEY_1
        )
        for n in range(21)
    ]
    assert [f.status_code for f in folders] == [201] * 20 + [429]
    assert folders[-1].content == b""
    assert len(fake_hevy.account(KEY_1["api-key"]).folders) == 1 + 20  # the seeded one
    elsewhere = await fake_hevy_client.post(
        "/v1/routine_folders", json={"routine_folder": {"title": "B"}}, headers=other
    )
    assert elsewhere.status_code == 201
    fake_clock.advance(timedelta(minutes=5))
    again = await fake_hevy_client.put(path, json={"routine": ROUTINE_BODY}, headers=KEY_1)
    assert again.status_code == 200


@pytest.mark.parametrize("limit", [0, 1])
async def test_routine_creates_have_their_own_limit(
    fake_hevy_client: httpx.AsyncClient, fake_hevy: FakeHevyState, limit: int
) -> None:
    fake_hevy.update_config({"routine_creates_per_5min": limit})
    statuses = [
        (
            await fake_hevy_client.post(
                "/v1/routines", json={"routine": ROUTINE_BODY}, headers=KEY_1
            )
        ).status_code
        for _ in range(2)
    ]
    assert statuses == [201] * limit + [429] * (2 - limit)


async def test_a_lost_answer_is_a_502_after_the_write_is_stored(
    fake_hevy_client: httpx.AsyncClient, fake_hevy: FakeHevyState
) -> None:
    """`lose_create_answers`: the next writes are stored, then answered 502 (a test of a create
    made once, P9.17); the count runs down."""
    account = fake_hevy.account(KEY_1["api-key"])
    assert account is not None
    before = len(account.routines), len(account.folders), len(account.templates)
    fake_hevy.update_config({"lose_create_answers": 3})
    lost = [
        await fake_hevy_client.post("/v1/routines", json={"routine": ROUTINE_BODY}, headers=KEY_1),
        await fake_hevy_client.post(
            "/v1/routine_folders", json={"routine_folder": {"title": "F"}}, headers=KEY_1
        ),
        await fake_hevy_client.post(
            "/v1/exercise_templates",
            json={
                "exercise": {
                    "title": "Landmine Press",
                    "exercise_type": "weight_reps",
                    "equipment_category": "barbell",
                    "muscle_group": "shoulders",
                }
            },
            headers=KEY_1,
        ),
    ]
    assert [r.status_code for r in lost] == [502, 502, 502]
    after = len(account.routines), len(account.folders), len(account.templates)
    assert after == (before[0] + 1, before[1] + 1, before[2] + 1)
    kept = await fake_hevy_client.post(
        "/v1/routines", json={"routine": ROUTINE_BODY}, headers=KEY_1
    )
    assert kept.status_code == 201
    assert fake_hevy.config.lose_create_answers == 0
