"""P9.5, ADR 0045 ("Schedule"): an hourly cron queues one review per user whose local time is
Sunday 20:00 or later, with that Sunday as the review's date. P9.6, ADR 0046: and beside it one of
the user's calorie and protein targets, each for who has something of its kind to review."""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import update
from structlog.testing import capture_logs

from tests.support.accounts import create_user
from tests.support.lifters import Sessions, add_lifter, add_rows
from tests.support.proposals import (
    SUNDAY,
    add_nutrition_proposal,
    add_proposal,
    protein_target,
    sets_change,
    volume_reason,
)
from trainsync.core.jobs import ArqJobQueue, create_arq_redis
from trainsync.core.settings import Settings
from trainsync.entrypoints.worker.settings import WorkerSettings
from trainsync.modules.auth.models import User
from trainsync.modules.auth.repository import UserRepository
from trainsync.modules.nutrition.models import NutritionProfile
from trainsync.modules.proposals.models import Proposal
from trainsync.modules.proposals.tasks import (
    PROPOSALS_CTX_KEY,
    ProposalDeps,
    schedule_program_reviews,
)
from trainsync.modules.stats.models import Goal
from trainsync.modules.training.models import Program


@pytest.fixture
async def queue(integration_settings: Settings) -> AsyncIterator[ArqJobQueue]:
    pool = create_arq_redis(integration_settings)
    yield ArqJobQueue(pool)
    await pool.aclose()


def _ctx(
    sessionmaker: Sessions, settings: Settings, queue: ArqJobQueue, now: datetime
) -> dict[str, object]:
    return {PROPOSALS_CTX_KEY: ProposalDeps(sessionmaker, settings, lambda: now, queue)}


async def _jobs(queue: ArqJobQueue) -> list[tuple[str, tuple[object, ...], str]]:
    """(function, arguments, job id) of every queued job, by user."""
    jobs = [(j.function, tuple(j.args), j.job_id or "") for j in await queue.pool.queued_jobs()]
    return sorted(jobs, key=lambda job: str(job[1]))


async def _users(sessionmaker: Sessions) -> dict[str, int]:
    """Seven users by name, five of whom a review can concern."""
    zones = {
        "los angeles": "America/Los_Angeles",
        "istanbul": "Europe/Istanbul",
        "tokyo": "Asia/Tokyo",
        "kolkata": "Asia/Kolkata",
        "deleted": "Europe/Istanbul",
        "waiting": "Europe/Istanbul",
    }
    users = {
        name: await add_lifter(sessionmaker, f"user-{i}@example.com", ZoneInfo(zone))
        for i, (name, zone) in enumerate(zones.items())
    }
    waiting = users["waiting"]
    await add_proposal(
        sessionmaker, waiting.id, waiting.program, [sets_change(1, 3, 4)], [volume_reason()]
    )
    async with sessionmaker.begin() as session:
        await session.execute(
            update(Program).where(Program.user_id == waiting.id).values(active=False)
        )
        await UserRepository(session).mark_deleted(users["deleted"].id, datetime.now(UTC))
    # No program and no proposal.
    idle = await create_user(sessionmaker, "idle@example.com", timezone="Europe/Istanbul")
    return {"idle": idle.id, **{name: who.id for name, who in users.items()}}


@pytest.mark.parametrize(
    ("now", "names"),
    [
        # Tokyo Sunday 23:37, Kolkata 20:07, Istanbul 17:37, Los Angeles 06:37.
        pytest.param(datetime(2026, 12, 13, 14, 37, tzinfo=UTC), ["tokyo", "kolkata"], id="14:37"),
        # Tokyo Monday 02:37, Kolkata 23:07, Istanbul 20:37.
        pytest.param(
            datetime(2026, 12, 13, 17, 37, tzinfo=UTC),
            ["istanbul", "kolkata", "waiting"],
            id="17:37",
        ),
        # Los Angeles 19:37, everybody else on Monday; an hour later 20:37.
        pytest.param(datetime(2026, 12, 14, 3, 37, tzinfo=UTC), [], id="Monday 03:37"),
        pytest.param(datetime(2026, 12, 14, 4, 37, tzinfo=UTC), ["los angeles"], id="Monday 04:37"),
    ],
)
async def test_each_user_s_review_is_queued_on_their_sunday_evening(
    sessionmaker: Sessions,
    integration_settings: Settings,
    queue: ArqJobQueue,
    now: datetime,
    names: list[str],
) -> None:
    """Who has no active program is due while a proposal of theirs waits: it has to expire. A
    deleted account and one with neither are not."""
    users = await _users(sessionmaker)
    ctx = _ctx(sessionmaker, integration_settings, queue, now)
    with capture_logs() as logs:
        assert await schedule_program_reviews(ctx) == len(names)
    due = sorted((users[name] for name in names), key=str)
    expected = [("review_program", (i, SUNDAY), f"proposals-review:{i}") for i in due]
    assert await _jobs(queue) == expected
    line = {"event": "program_reviews_scheduled", "log_level": "info"}
    assert logs == [{**line, "hour": now.hour, "users": len(names), "nutrition_users": 0}]

    # Another run while they wait queues none of them a second time.
    assert await schedule_program_reviews(ctx) == 0
    assert await _jobs(queue) == expected


ISTANBUL = "Europe/Istanbul"
WEIGHT, ENDED, FAT = ("weight", True), ("weight", False), ("body_fat_pct", True)
# By name: the zone, whether there is a nutrition profile, the goal, whether there is an active
# program, and a proposal with its kind and status.
EATERS: dict[str, tuple[str, bool, tuple[str, bool] | None, bool, tuple[str, str] | None]] = {
    "los angeles": ("America/Los_Angeles", True, WEIGHT, False, None),
    "tokyo": ("Asia/Tokyo", True, WEIGHT, False, None),
    "kathmandu": ("Asia/Kathmandu", True, WEIGHT, False, None),
    "both": (ISTANBUL, True, WEIGHT, True, None),
    "program alone": (ISTANBUL, False, None, True, None),
    "profile alone": (ISTANBUL, True, None, False, None),
    "goal alone": (ISTANBUL, False, WEIGHT, False, None),
    "goal ended": (ISTANBUL, True, ENDED, False, None),
    "another goal": (ISTANBUL, True, FAT, False, None),
    "targets wait": (ISTANBUL, False, None, False, ("nutrition", "pending")),
    "targets answered": (ISTANBUL, False, None, False, ("nutrition", "rejected")),
    "program waits": (ISTANBUL, False, None, False, ("program", "pending")),
    "program answered": (ISTANBUL, False, None, False, ("program", "rejected")),
    "deleted": (ISTANBUL, True, WEIGHT, True, ("nutrition", "pending")),
}


async def _eaters(sessionmaker: Sessions) -> dict[str, int]:
    users = {}
    for number, (name, (zone, has_profile, goal, planned, proposal)) in enumerate(EATERS.items()):
        who = await add_lifter(sessionmaker, f"eater-{number}@example.com", ZoneInfo(zone))
        users[name] = who.id
        rows: list[object] = []
        if has_profile:
            rows.append(
                NutritionProfile(
                    user_id=who.id,
                    sex="female",
                    birth_year=1990,
                    height_cm=Decimal("170.0"),
                    activity_baseline="light",
                )
            )
        if goal is not None:
            kind, active = goal
            rows.append(Goal(user_id=who.id, kind=kind, target=Decimal(20), active=active))
        await add_rows(sessionmaker, *rows)
        if proposal is not None and proposal[0] == "nutrition":
            await add_nutrition_proposal(sessionmaker, who.id, [protein_target(None)])
        elif proposal is not None:
            changes = [sets_change(1, 3, 4)]
            await add_proposal(sessionmaker, who.id, who.program, changes, [volume_reason()])
        async with sessionmaker.begin() as session:
            if not planned:
                ended = update(Program).where(Program.user_id == who.id).values(active=False)
                await session.execute(ended)
            if proposal is not None and proposal[1] == "rejected":
                decided = {"status": "rejected", "decided_at": datetime.now(UTC)}
                await session.execute(
                    update(Proposal).where(Proposal.user_id == who.id).values(**decided)
                )
            if name == "deleted":
                await UserRepository(session).mark_deleted(who.id, datetime.now(UTC))
    return users


@pytest.mark.parametrize(
    ("now", "targets", "programs"),
    [
        # Tokyo Sunday 23:37, Kathmandu 20:22, Istanbul 17:37.
        pytest.param(
            datetime(2026, 12, 13, 14, 37, tzinfo=UTC), ["tokyo", "kathmandu"], [], id="14:37"
        ),
        # Tokyo Monday 02:37, Kathmandu 23:22, Istanbul 20:37.
        pytest.param(
            datetime(2026, 12, 13, 17, 37, tzinfo=UTC),
            ["kathmandu", "both", "targets wait"],
            ["both", "program alone", "program waits"],
            id="17:37",
        ),
        pytest.param(
            datetime(2026, 12, 14, 4, 37, tzinfo=UTC), ["los angeles"], [], id="Monday 04:37"
        ),
    ],
)
async def test_a_review_is_queued_for_who_has_something_of_its_kind(
    sessionmaker: Sessions,
    integration_settings: Settings,
    queue: ArqJobQueue,
    now: datetime,
    targets: list[str],
    programs: list[str],
) -> None:
    """The targets' needs a nutrition profile and an active weight goal, program or not. A proposal
    that waits is a reason for the review of its own kind alone, whatever else is gone."""
    users = await _eaters(sessionmaker)
    ctx = _ctx(sessionmaker, integration_settings, queue, now)
    with capture_logs() as logs:
        assert await schedule_program_reviews(ctx) == len(targets) + len(programs)
    expected = [
        (job, (users[name], SUNDAY), f"{prefix}:{users[name]}")
        for job, prefix, names in (
            ("review_nutrition", "nutrition-review", targets),
            ("review_program", "proposals-review", programs),
        )
        for name in names
    ]
    assert sorted(await _jobs(queue)) == sorted(expected)
    (line,) = logs
    assert (line["users"], line["nutrition_users"]) == (len(programs), len(targets))

    # Another run while they wait queues none of them a second time.
    assert await schedule_program_reviews(ctx) == 0
    assert sorted(await _jobs(queue)) == sorted(expected)


async def test_a_zone_that_does_not_load_holds_up_nobody_else(
    sessionmaker: Sessions, integration_settings: Settings, queue: ArqJobQueue
) -> None:
    """No write path lets one in; the tables' names change with the system's time-zone data."""
    istanbul = ZoneInfo("Europe/Istanbul")
    lost = await add_lifter(sessionmaker, "lost@example.com", istanbul)
    found = await add_lifter(sessionmaker, "found@example.com", istanbul)
    async with sessionmaker.begin() as session:
        await session.execute(
            update(User).where(User.id == lost.id).values(timezone="Mars/Olympus")
        )
    now = datetime(2026, 12, 13, 17, 37, tzinfo=UTC)
    with capture_logs() as logs:
        assert (
            await schedule_program_reviews(_ctx(sessionmaker, integration_settings, queue, now))
            == 1
        )
    assert [job[1] for job in await _jobs(queue)] == [(found.id, date(2026, 12, 13))]
    assert logs[0] == {
        "event": "program_review_zone_unknown",
        "log_level": "warning",
        "user_id": lost.id,
    }


def test_the_worker_runs_the_cron_hourly_at_minute_37() -> None:
    (job,) = [c for c in WorkerSettings.cron_jobs if c.name == "schedule_program_reviews"]
    assert (job.minute, job.hour, job.weekday, job.run_at_startup) == ({37}, None, None, False)
