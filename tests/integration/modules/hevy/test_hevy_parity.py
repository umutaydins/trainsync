"""P9.14 acceptance: statistics, records and `last_performance` over an imported history equal
the same history logged through `/v1/training` (one fixture, two paths; ADR 0040, "Raw plus
projection").

Alice imports six invented workouts from fake_hevy; bob logs the same workouts through the API.
Bob's sets are written from the fixture by hand, as the bot numbers them (`set_index` running per
exercise over the workout) and at the times ADR 0040 gives (evenly spaced from start to end), so
a change in the projection shows as a difference. The API takes weights in 0.25 kg steps, rpe in
0.5 steps and `set_index` up to 100: the fixture keeps to these.
"""

import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_hevy.seed import FakeExercise, FakeSet, FakeWorkout, template
from fake_hevy.state import FakeHevyState
from tests.support.accounts import Account, signed_in
from tests.support.hevy_connections import KEY_1, connect_hevy
from tests.support.hevy_links import builtin_id, job_ctx
from trainsync.core.crypto import TokenCipher
from trainsync.integrations.hevy.client import HevyClient
from trainsync.modules.hevy.tasks import hevy_backfill, hevy_sync_templates

BENCH, SQUAT, DEADLIFT, ROW = "79D0BB3A", "D04AC939", "C6272009", "55E6546F"
PUSH_UP, PULL_UP = "392887AA", "1B2B1E7C"  # `reps_only`: the weight sent, or 0
SLUGS = {
    BENCH: "bench-press",
    SQUAT: "back-squat",
    DEADLIFT: "deadlift",
    ROW: "barbell-row",
    PUSH_UP: "push-up",
    PULL_UP: "pull-up",
}
Set = tuple[str, float | None, int, float | None]  # Hevy's set type, weight, reps, rpe
# (day, title, exercises): six workouts over three weeks, from 17:00 to 18:00 UTC.
HISTORY: list[tuple[int, str, list[tuple[str, list[Set]]]]] = [
    (
        0,
        "Push A",
        [
            (BENCH, [("warmup", 40, 10, None), ("normal", 60, 8, 8), ("normal", 62.5, 6, 9)]),
            (PUSH_UP, [("normal", None, 20, None)]),
            (BENCH, [("dropset", 50, 10, 8.5)]),  # the bench again, later in the workout
        ],
    ),
    (
        2,
        "Legs A",
        [
            (SQUAT, [("warmup", 60, 5, None), ("normal", 100, 5, 8), ("normal", 100, 5, 8.5)]),
            (DEADLIFT, [("normal", 140, 3, 9)]),
        ],
    ),
    (
        4,
        "Pull A",
        [
            (ROW, [("normal", 60, 8, None), ("normal", 62.5, 8, 8)]),
            (PULL_UP, [("normal", 10, 6, 9), ("failure", 10, 5, 10)]),
        ],
    ),
    (
        8,
        "Push B",
        [
            (BENCH, [("warmup", 40, 10, None), ("normal", 62.5, 8, 8.5), ("normal", 65, 5, 9.5)]),
            (PUSH_UP, [("normal", None, 25, None), ("normal", 5, 15, None)]),
        ],
    ),
    (
        11,
        "Legs B",
        [
            (SQUAT, [("normal", 102.5, 5, 8.5), ("normal", 105, 3, 9)]),
            (DEADLIFT, [("warmup", 100, 5, None), ("normal", 145, 3, 9.5)]),
        ],
    ),
    (
        15,
        "Pull B",
        [
            (ROW, [("normal", 65, 8, 8)]),
            (PULL_UP, [("normal", 12.5, 6, 9)]),
            (BENCH, [("normal", 67.5, 3, 10)]),
        ],
    ),
]


def _base() -> datetime:
    """17:00 UTC a month ago: within every default window of the reads, on any day."""
    return (datetime.now(UTC) - timedelta(days=30)).replace(
        hour=17, minute=0, second=0, microsecond=0
    )


def _times(start: datetime, count: int) -> list[datetime]:
    """ADR 0040: the k-th of `count` sets at `start + hour * (k + 1) / count`, in whole
    microseconds."""
    hour = 3600 * 1_000_000
    return [start + timedelta(microseconds=hour * (k + 1) // count) for k in range(count)]


def _fake_history(base: datetime) -> dict[str, FakeWorkout]:
    workouts = {}
    for position, (day, title, exercises) in enumerate(HISTORY):
        start = base + timedelta(days=day)
        workout = FakeWorkout(
            id=f"0d3c2b1a-0000-4000-8000-00000000f00{position}",
            title=title,
            start_time=start,
            end_time=start + timedelta(hours=1),
            created_at=start + timedelta(hours=1, minutes=1),
            updated_at=start + timedelta(hours=1, minutes=1),
            exercises=[
                FakeExercise(
                    index,
                    template(template_id),
                    [
                        FakeSet(s, kind, weight, reps, rpe=rpe)
                        for s, (kind, weight, reps, rpe) in enumerate(sets)
                    ],
                )
                for index, (template_id, sets) in enumerate(exercises)
            ],
        )
        workouts[workout.id] = workout
    return workouts


async def _log_by_hand(
    api: httpx.AsyncClient, base: datetime, exercise_ids: dict[str, int]
) -> None:
    """Bob's history through `/v1/training`, from the fixture alone."""
    for day, title, exercises in HISTORY:
        start = base + timedelta(days=day)
        started = await api.put(
            f"/v1/training/workouts/{uuid.uuid4()}",
            json={"started_at": start.isoformat(), "notes": title},
        )
        assert started.status_code == 201, started.text
        workout_id = started.json()["id"]
        flat = [(t, s) for t, sets in exercises for s in sets]
        next_index: dict[str, int] = defaultdict(int)
        for (template_id, (kind, weight, reps, rpe)), done_at in zip(
            flat, _times(start, len(flat)), strict=True
        ):
            body = {
                "exercise_id": exercise_ids[template_id],
                "set_index": next_index[template_id],
                "reps": reps,
                "weight_kg": weight or 0,
                "rpe": rpe,
                "is_warmup": kind == "warmup",
                "completed_at": done_at.isoformat(),
            }
            next_index[template_id] += 1
            logged = await api.put(
                f"/v1/training/workouts/{workout_id}/sets/{uuid.uuid4()}", json=body
            )
            assert logged.status_code == 201, logged.text
        finished = await api.post(
            f"/v1/training/workouts/{workout_id}/finish",
            json={"ended_at": (start + timedelta(hours=1)).isoformat()},
        )
        assert finished.status_code == 200, finished.text


# Values that differ by user or by path and say nothing about the history.
DROPPED = {"id", "client_id", "source", "notes", "skipped_sets", "program_day_id", "program_id"}


def _normal(value: Any, positions: dict[int, int]) -> Any:
    """The answer without ids, with each workout id replaced by the workout's position."""
    if isinstance(value, dict):
        return {
            key: positions.get(item, item) if key == "workout_id" else _normal(item, positions)
            for key, item in value.items()
            if key not in DROPPED
        }
    if isinstance(value, list):
        return [_normal(item, positions) for item in value]
    return value


async def _get(api: httpx.AsyncClient, path: str, **params: object) -> Any:
    answer = await api.get(path, params=params)
    assert answer.status_code == 200, (path, answer.text)
    return answer.json()


async def _reads(
    api: httpx.AsyncClient, base: datetime, exercise_ids: dict[str, int]
) -> dict[str, Any]:
    """Every read of the acceptance row, for one user."""
    workouts = (await _get(api, "/v1/training/workouts", limit=50))["items"]
    ids = [w["id"] for w in sorted(workouts, key=lambda w: w["started_at"])]
    positions = {workout_id: position for position, workout_id in enumerate(ids)}
    window = {"from": (base - timedelta(days=7)).date(), "to": (base + timedelta(days=28)).date()}
    bench = exercise_ids[BENCH]
    found: dict[str, Any] = {
        "training prs": await _get(api, "/v1/training/prs"),
        "bench progress": await _get(api, f"/v1/training/exercises/{bench}/progress", **window),
        "weekly volume": await _get(api, "/v1/training/volume/weekly", **window),
        "summary": await _get(api, "/v1/stats/summary", period="all"),
        "stats prs": await _get(api, "/v1/stats/prs"),
        "tonnage": await _get(api, "/v1/stats/series", metric="tonnage_kg", period="all"),
        "reps": await _get(api, "/v1/stats/series", metric="reps", period="all"),
    }
    for year in sorted({base.year, (base + timedelta(days=15)).year}):
        found[f"heatmap {year}"] = await _get(api, "/v1/stats/heatmap", year=year)
    for position, workout_id in enumerate(ids):
        found[f"workout {position}"] = await _get(api, f"/v1/training/workouts/{workout_id}")

    # A program day of the bench and the squat, and a workout of it: what it suggests.
    program = await api.post(
        "/v1/training/programs",
        json={
            "name": "Two lifts",
            "goal": "strength",
            "days": [
                {
                    "name": "Day A",
                    "exercises": [
                        {
                            "exercise_id": bench,
                            "sets": 3,
                            "rep_min": 5,
                            "rep_max": 8,
                            "rest_seconds": 120,
                        },
                        {
                            "exercise_id": exercise_ids[SQUAT],
                            "sets": 3,
                            "rep_min": 3,
                            "rep_max": 5,
                            "rest_seconds": 180,
                        },
                    ],
                }
            ],
        },
    )
    assert program.status_code == 201, program.text
    day_id = program.json()["days"][0]["id"]
    planned = await api.put(
        f"/v1/training/workouts/{uuid.uuid4()}",
        json={"program_day_id": day_id, "started_at": (base + timedelta(days=20)).isoformat()},
    )
    assert planned.status_code == 201, planned.text
    found["planned"] = [
        {key: item[key] for key in ("last_performance", "suggestion")}
        for item in planned.json()["planned"]
    ]
    return _normal(found, positions)


async def test_an_imported_history_reads_like_the_same_history_logged_here(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    bob: Account,
    fake_hevy: FakeHevyState,
) -> None:
    base = _base()
    account = fake_hevy.account_number(1)
    account.workouts = _fake_history(base)
    account.deleted.clear()
    exercise_ids = {t: await builtin_id(sessionmaker, slug) for t, slug in SLUGS.items()}

    await connect_hevy(sessionmaker, cipher, alice.id, hevy_user_id=account.id, key=KEY_1)
    templates = job_ctx(sessionmaker, cipher, hevy_client, f"hevy-templates:{alice.id}")
    assert await hevy_sync_templates(templates, alice.id) == "synced"
    ctx = job_ctx(sessionmaker, cipher, hevy_client, f"hevy-backfill:{alice.id}")
    assert await hevy_backfill(ctx, alice.id) == "finished"
    async with signed_in(app, bob) as api:
        await _log_by_hand(api, base, exercise_ids)

    async with signed_in(app, alice) as api:
        imported = await _reads(api, base, exercise_ids)
    async with signed_in(app, bob) as api:
        logged = await _reads(api, base, exercise_ids)

    # The history is there, and every set of it was stored.
    sets = sum(len(sets) for _, _, exercises in HISTORY for _, sets in exercises)
    assert sum(len(imported[f"workout {n}"]["sets"]) for n in range(len(HISTORY))) == sets
    assert imported["planned"][0]["last_performance"] is not None
    for read in logged:
        assert imported[read] == logged[read], read
