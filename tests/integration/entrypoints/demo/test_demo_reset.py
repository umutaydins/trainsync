"""The demo reset (P7.9) against real Postgres: wipe + seed, idempotent, served read-only; its
Hevy workouts without any Hevy connection (P9.19); its goals and body fat, and the proposals that
the rules write from them (P9.10)."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from arq import create_pool
from arq.worker import Worker
from asgi_lifespan import LifespanManager
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import TEST_ENV
from trainsync.core.jobs import redis_settings
from trainsync.core.settings import Settings, get_settings
from trainsync.entrypoints.api.app import create_app
from trainsync.entrypoints.demo import seed, store
from trainsync.entrypoints.demo.__main__ import main as demo_cli
from trainsync.entrypoints.demo.store import DemoModeRequiredError, reset
from trainsync.entrypoints.demo.worker import DemoWorkerSettings
from trainsync.modules.activities.models import Activity
from trainsync.modules.body.models import BodyMeasurement
from trainsync.modules.hevy.models import (
    HevyApiKey,
    HevyConnection,
    HevyExerciseLink,
    HevyRoutine,
    HevyWorkout,
)
from trainsync.modules.nutrition.models import FoodLog
from trainsync.modules.proposals.models import Proposal
from trainsync.modules.stats.models import Goal
from trainsync.modules.sync.models import WebhookEvent
from trainsync.modules.training.models import (
    Exercise,
    Program,
    ProgramVersion,
    Workout,
    WorkoutSource,
)
from trainsync.modules.training.program_snapshot import ProgramSnapshot, snapshot_of
from trainsync.modules.training.repository import ProgramRepository

NOW = datetime(2026, 10, 18, 9, 30, tzinfo=UTC)
KEY = {"X-API-Key": "test-api-key"}


@pytest.fixture
def demo_settings(integration_settings: Settings) -> Settings:
    return integration_settings.model_copy(update={"demo_mode": True})


@pytest.fixture
def utc_demo_settings(demo_settings: Settings) -> Settings:
    """The demo in the time zone `compose.demo.yml` gives it."""
    return demo_settings.model_copy(update={"checkin_tz": "UTC"})


async def _count(sessionmaker: async_sessionmaker[AsyncSession], model: type[object]) -> int:
    async with sessionmaker() as session:
        return await session.scalar(select(func.count()).select_from(model)) or 0


async def test_reset_refuses_outside_demo_mode(
    integration_settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    with pytest.raises(DemoModeRequiredError):
        await reset(integration_settings, sessionmaker, lambda: NOW)


async def test_reset_wipes_and_seeds_the_same_data_twice(
    demo_settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    async with sessionmaker.begin() as session:
        session.add(
            Exercise(
                slug="custom-x",
                name="Custom",
                primary_muscle="core",
                equipment="bodyweight",
                is_custom=True,
            )
        )
    library = await _count(sessionmaker, Exercise) - 1

    first = await reset(demo_settings, sessionmaker, lambda: NOW)
    second = await reset(demo_settings, sessionmaker, lambda: NOW)

    assert first == second
    assert await _count(sessionmaker, Activity) == first.activities
    assert await _count(sessionmaker, Workout) == first.workouts
    assert await _count(sessionmaker, FoodLog) == first.food_logs
    assert await _count(sessionmaker, Exercise) == library


async def test_the_demo_program_has_its_first_version_and_its_workouts_follow_it(
    demo_settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    """P9.4: the seed writes its program through `ProgramRepository.add`."""
    summary = await reset(demo_settings, sessionmaker, lambda: NOW)
    async with sessionmaker() as session:
        program = (await session.scalars(select(Program))).one()
        versions = list(await session.scalars(select(ProgramVersion)))
        tree = await ProgramRepository(session, program.user_id).tree(program.id)
        workouts = list(await session.scalars(select(Workout)))
    assert tree is not None
    assert program.current_version == 1
    assert [(v.user_id, v.program_id, v.version, v.change_source) for v in versions] == [
        (program.user_id, program.id, 1, "user")
    ]
    assert ProgramSnapshot.model_validate(versions[0].snapshot) == snapshot_of(
        tree.program, tree.days
    )
    assert len(tree.days) == 4
    assert len(workouts) == summary.workouts > 0
    assert {w.program_version_id for w in workouts} == {versions[0].id}


@pytest.fixture
async def demo_api(
    demo_settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]
) -> AsyncIterator[httpx.AsyncClient]:
    await reset(demo_settings, sessionmaker, lambda: NOW)
    app = create_app(demo_settings)
    app.state.clock = lambda: NOW
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:
            yield client


async def test_the_demo_api_serves_the_seed_and_refuses_writes(
    demo_api: httpx.AsyncClient,
) -> None:
    activities = (await demo_api.get("/v1/activities", headers=KEY)).json()
    assert len(activities["items"]) > 0
    workouts = (await demo_api.get("/v1/training/workouts", headers=KEY)).json()
    assert len(workouts["items"]) > 0
    active = await demo_api.get("/v1/training/programs/active", headers=KEY)
    assert active.json()["name"] == "Upper/Lower 4-day"
    assert active.json()["version"] == 1
    checkins = await demo_api.get(
        "/v1/checkins", params={"from": "2026-10-01", "to": "2026-10-17"}, headers=KEY
    )
    assert checkins.status_code == 200
    assert len(checkins.json()["items"]) == 17
    status = (await demo_api.get("/v1/sync/status", headers=KEY)).json()
    assert status["athletes"][0]["incremental"]["status"] == "succeeded"
    nutrition = await demo_api.get("/v1/nutrition/summary/weekly", headers=KEY)
    assert nutrition.status_code == 200

    refused = await demo_api.put("/v1/nutrition/profile", headers=KEY, json={})
    assert refused.status_code == 403
    assert refused.json() == {"detail": "This is a read-only demo."}


async def test_the_demo_shows_hevy_workouts_without_any_hevy_connection(
    demo_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    demo_api: httpx.AsyncClient,
) -> None:
    """P9.19 scope item 6 (ADR 0028, 0040): the seed's Hevy workouts are stored as `hevy`, and
    the demo serves them with the badge's `source` and no skipped sets, while Hevy is off and no
    Hevy connection, key, raw copy, link, routine or webhook event exists."""
    assert demo_settings.hevy_enabled is False
    dataset = seed.build_dataset(NOW, demo_settings.checkin_zone)
    expected = sum(w.source == seed.HEVY_SOURCE for w in dataset.workouts)
    async with sessionmaker() as session:
        hevy = list(
            await session.scalars(
                select(Workout).where(Workout.source == WorkoutSource.HEVY).order_by(Workout.id)
            )
        )
    assert len(hevy) == expected > 0
    for model in (HevyConnection, HevyApiKey, HevyExerciseLink, HevyWorkout, HevyRoutine):
        assert await _count(sessionmaker, model) == 0, model.__tablename__
    assert await _count(sessionmaker, WebhookEvent) == 0

    page = await demo_api.get("/v1/training/workouts", params={"limit": 10}, headers=KEY)
    assert page.status_code == 200
    assert {w["source"] for w in page.json()["items"]} == {"app", "hevy"}
    detail = await demo_api.get(f"/v1/training/workouts/{hevy[0].id}", headers=KEY)
    assert detail.status_code == 200
    assert detail.json()["source"] == "hevy"
    assert detail.json()["skipped_sets"] == {}
    off = await demo_api.get("/v1/me/hevy", headers=KEY)
    assert off.status_code == 404
    assert off.json() == {"detail": "Not Found"}
    set_path = f"/v1/training/workouts/{hevy[0].id}/sets/{uuid.uuid4()}"
    for method, path in (("PUT", set_path), ("PUT", "/v1/me/hevy"), ("POST", "/webhooks/hevy")):
        refused = await demo_api.request(method, path, headers=KEY, json={})
        assert refused.status_code == 403, path
        assert refused.json() == {"detail": "This is a read-only demo."}


async def test_the_demo_worker_runs_the_reset(
    demo_settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    worker = Worker(
        functions=DemoWorkerSettings.functions,
        on_startup=DemoWorkerSettings.on_startup,
        on_shutdown=DemoWorkerSettings.on_shutdown,
        redis_settings=redis_settings(demo_settings),
        ctx={"settings": demo_settings, "clock": lambda: NOW},
        burst=True,
        poll_delay=0.01,
        handle_signals=False,
    )
    pool = await create_pool(redis_settings(demo_settings))
    await pool.enqueue_job("demo_reset_job")
    await pool.aclose()
    try:
        await worker.async_run()
        assert worker.jobs_complete == 1
    finally:
        await worker.close()
    assert await _count(sessionmaker, Activity) > 0


def test_the_cli_resets_only_in_demo_mode(
    demo_settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env = {**TEST_ENV, "DATABASE_URL": demo_settings.database_url, "WORKER_METRICS_PORT": "0"}
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("DEMO_MODE", "false")
    assert demo_cli(["reset"]) == 2
    assert "DEMO_MODE is not true" in capsys.readouterr().err
    get_settings.cache_clear()
    monkeypatch.setenv("DEMO_MODE", "true")
    assert demo_cli(["reset"]) == 0
    assert "demo reset: ResetSummary(activities=" in capsys.readouterr().out


# ---------------------------------------------------------------- goals and proposals (P9.10)

# Each weekday at the time of the nightly reset. What the seed draws depends on the weekday alone.
RESETS = [datetime(2026, 12, 21, 3, 0, tzinfo=UTC) + timedelta(days=n) for n in range(7)]
LAST_SUNDAY = date(2026, 12, 20)  # of each of them: the seventh is a Sunday that has only begun


async def _stored(sessionmaker: async_sessionmaker[AsyncSession]) -> list[tuple[object, ...]]:
    """What the reset wrote of P9.10's rows, without the database's own time of writing."""
    async with sessionmaker() as session:
        proposals = await session.scalars(select(Proposal).order_by(Proposal.id))
        goals = await session.scalars(select(Goal).order_by(Goal.id))
        versions = await session.scalars(select(ProgramVersion))
        return [
            *(
                (p.id, p.kind, p.status, p.source, p.review_date, p.payload, p.reasons)
                for p in proposals
            ),
            *((g.id, g.kind, g.target, g.target_date, g.active, g.created_at) for g in goals),
            *((v.version, v.created_at) for v in versions),
        ]


@pytest.mark.parametrize("now", RESETS, ids=[f"{now:%a}" for now in RESETS])
async def test_each_day_the_rules_leave_one_pending_proposal_of_each_kind(
    now: datetime, utc_demo_settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    """Whatever the weekday, the reviews of the last Sunday that is over have something to ask,
    and what they ask can still be approved. A weekday without a proposal is a change to the seed's
    facts, never a proposal written by hand (ADR 0028)."""
    summary = await reset(utc_demo_settings, sessionmaker, lambda: now)
    async with sessionmaker() as session:
        rows = list(await session.scalars(select(Proposal).order_by(Proposal.id)))
        program = (await session.scalars(select(Program))).one()
    assert summary.proposals == 2
    assert [(p.kind, p.status, p.source) for p in rows] == [
        ("program", "pending", "rules"),
        ("nutrition", "pending", "rules"),
    ]
    assert [p.review_date for p in rows] == [LAST_SUNDAY, LAST_SUNDAY]
    assert (rows[0].program_id, rows[0].base_version) == (program.id, program.current_version)

    app = create_app(utc_demo_settings)
    app.state.clock = lambda: now
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:
            answer = await client.get("/v1/proposals", params={"status": "pending"}, headers=KEY)
    assert answer.status_code == 200
    targets, training = answer.json()["items"]
    assert (training["kind"], training["stale"]) == ("program", False)
    assert (targets["kind"], targets["stale"]) == ("nutrition", False)
    assert [c["change"] for c in targets["changes"]] == [
        {"type": "kcal_target_changed", "before": 2000, "after": 1850}
    ]


async def test_two_resets_write_the_same_goals_and_proposals(
    demo_settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await reset(demo_settings, sessionmaker, lambda: NOW)
    first = await _stored(sessionmaker)
    await reset(demo_settings, sessionmaker, lambda: NOW)
    assert len(first) == 5
    assert await _stored(sessionmaker) == first


async def test_no_proposal_is_written_where_the_rules_have_none(
    demo_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reset writes what the rules answer and nothing beside it (ADR 0028)."""
    asked: list[str] = []
    monkeypatch.setattr(store, "evaluate", lambda review: asked.append("program") or ())
    monkeypatch.setattr(store, "propose", lambda review: asked.append("targets") or ())
    summary = await reset(demo_settings, sessionmaker, lambda: NOW)
    assert asked == ["program", "targets"]
    assert summary.proposals == 0
    assert await _count(sessionmaker, Proposal) == 0


async def test_the_program_and_the_goals_start_with_the_twelve_weeks(
    demo_settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    """The rules on loads count no session before the program's version, and a goal's progress
    counts from the day it was set."""
    summary = await reset(demo_settings, sessionmaker, lambda: NOW)
    start = seed.build_dataset(NOW, demo_settings.checkin_zone).started_at
    async with sessionmaker() as session:
        program = (await session.scalars(select(Program))).one()
        version = (await session.scalars(select(ProgramVersion))).one()
        goals = list(await session.scalars(select(Goal).order_by(Goal.id)))
    assert (program.created_at, version.created_at) == (start, start)
    assert [(g.kind, g.target, g.active, g.created_at) for g in goals] == [
        ("weight", Decimal("77.00"), True, start),
        ("running_km", Decimal("15.00"), True, start),
    ]
    assert await _count(sessionmaker, BodyMeasurement) == summary.body_measurements


async def test_the_demo_api_shows_goals_body_fat_and_proposals_and_refuses_the_decision(
    sessionmaker: async_sessionmaker[AsyncSession], demo_api: httpx.AsyncClient
) -> None:
    goals = await demo_api.get("/v1/goals", headers=KEY)
    assert goals.status_code == 200
    weight, running = goals.json()["items"]
    assert (weight["kind"], running["kind"]) == ("weight", "running_km")
    for goal in (weight, running):
        progress = await demo_api.get(f"/v1/goals/{goal['id']}/progress", headers=KEY)
        assert progress.status_code == 200
        assert progress.json()["status"] == "ok", goal["kind"]
        assert progress.json()["start"] is not None, goal["kind"]

    fat = await demo_api.get("/v1/body/measurements", params={"kind": "body_fat_pct"}, headers=KEY)
    assert fat.status_code == 200
    assert len(fat.json()["items"]) == 12
    trend = await demo_api.get("/v1/body/trend", headers=KEY)
    assert trend.status_code == 200
    lean = trend.json()["lean_mass"]
    assert len(lean) == 12
    assert all(mass["derived"] for mass in lean)

    proposals = await demo_api.get("/v1/proposals", headers=KEY)
    assert proposals.status_code == 200
    ids = [p["id"] for p in proposals.json()["items"]]
    assert len(ids) == 2
    before = await _stored(sessionmaker)
    for proposal_id in ids:
        for decision in ("approve", "reject"):
            path = f"/v1/proposals/{proposal_id}/{decision}"
            refused = await demo_api.post(path, headers=KEY, json={})
            assert refused.status_code == 403, path
            assert refused.json() == {"detail": "This is a read-only demo."}
            assert refused.headers["x-trainsync-demo"] == "read-only"
    assert await _stored(sessionmaker) == before
