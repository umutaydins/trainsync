"""P9.6, ADR 0046: the weekly review of one user's calorie and protein targets, as the worker's job
runs it: what it proposes, what it expires, and what makes it do nothing.

Two users throughout (ADR 0035), far apart and with other numbers; Bob has a proposal of his own
that waits, and whatever the review of Alice does leaves his rows as they were. The job runs at ten
past midnight in Los Angeles, on Monday, and still reviews Sunday 13 December 2026.

- Alice, in Los Angeles: male, born 1991, 180 cm, 80.00 kg and 2500 kcal on every day up to the
  Saturday, so she burns 2500. Her goal of 75 kg without a date is 0.5 % a week, 440 kcal a day:
  2060. One step from 2400 is 2250. 1.6 x 80 = 128 g of protein, so 130 for 120. On the Sunday she
  ate 5000 kcal, which the review leaves out, and weighed 81.00 kg at 19:00, which is the weight of
  her BMR: 810 + 1125 - 175 + 5 = 1765.
- Bob, in Tokyo: female, born 1996, 168 cm, 61 kg and 2000 kcal a day. 0.5 % a week toward 58 kg is
  335.5 kcal a day: 1664.5. One step from 2000 is 1850. 110 g of protein are enough.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from arq.worker import Worker
from asgi_lifespan import LifespanManager
from sqlalchemy import delete, select, update
from structlog.testing import capture_logs

from tests.support.accounts import Account, signed_in
from tests.support.eaters import add_eater, day
from tests.support.hevy_links import NoQueue
from tests.support.lifters import SQUAT, Sessions, add_program, add_rows
from tests.support.proposals import (
    SUNDAY,
    add_nutrition_proposal,
    add_proposal,
    protein_target,
    sets_change,
    volume_reason,
)
from tests.support.reviews import ex, program
from trainsync.core.jobs import ArqJobQueue, create_arq_redis, redis_settings
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.entrypoints.worker.settings import WorkerSettings
from trainsync.modules.auth.models import User
from trainsync.modules.auth.repository import UserRepository
from trainsync.modules.body.models import MeasurementKind, MeasurementSource
from trainsync.modules.body.repository import BodyMeasurementRepository
from trainsync.modules.nutrition.models import FoodLog, NutritionProfile
from trainsync.modules.proposals.approval import approve, reject
from trainsync.modules.proposals.models import Proposal
from trainsync.modules.proposals.tasks import (
    PROPOSALS_CTX_KEY,
    ProposalDeps,
    review_nutrition,
    review_program,
)
from trainsync.modules.stats.models import Goal, GoalKind
from trainsync.modules.users.models import UserSettings

D = Decimal
WEEK = timedelta(weeks=1)
LOS_ANGELES, TOKYO = ZoneInfo("America/Los_Angeles"), ZoneInfo("Asia/Tokyo")
NOW = datetime(2026, 12, 14, 8, 10, tzinfo=UTC)
LAST_SUNDAY = SUNDAY - WEEK
GOAL_SET = datetime(2026, 11, 20, tzinfo=UTC)


@pytest.fixture
async def alice(sessionmaker: Sessions) -> Account:
    before = range(-20, 22)
    return await add_eater(
        sessionmaker,
        "alice@example.com",
        LOS_ANGELES,
        NutritionProfile(
            sex="male",
            birth_year=1991,
            height_cm=D("180.0"),
            activity_baseline="light",
            kcal_target=2400,
            protein_target_g=120,
        ),
        {**dict.fromkeys(before, 2500), 22: 5000},
        dict.fromkeys(before, 80.0),
        Goal(kind=GoalKind.WEIGHT.value, target=D("75.00"), active=True, created_at=GOAL_SET),
        [(datetime.combine(SUNDAY, time(19), LOS_ANGELES), "81.00")],  # Monday 03:00 in UTC
    )


@pytest.fixture
async def bob(sessionmaker: Sessions) -> Account:
    days = range(-20, 43)  # up to the fourth Sunday from the review on, day 43
    return await add_eater(
        sessionmaker,
        "bob@example.com",
        TOKYO,
        NutritionProfile(
            sex="female",
            birth_year=1996,
            height_cm=D("168.0"),
            activity_baseline="light",
            kcal_target=2000,
            protein_target_g=110,
        ),
        dict.fromkeys(days, 2000),
        dict.fromkeys(days, 61.0),
        Goal(kind=GoalKind.WEIGHT.value, target=D("58.00"), active=True, created_at=GOAL_SET),
    )


def _ctx(
    sessionmaker: Sessions, settings: Settings, now: datetime = NOW, *, auto_apply: bool = False
) -> dict[str, Any]:
    """The worker's ctx; `auto_apply` is the deployment's `AUTO_APPLY_MINOR`. Nothing may be
    queued."""
    settings = settings.model_copy(update={"auto_apply_minor": auto_apply})
    return {PROPOSALS_CTX_KEY: ProposalDeps(sessionmaker, settings, lambda: now, NoQueue())}


async def _waiting(sessionmaker: Sessions, who: Account, sunday: date = LAST_SUNDAY) -> int:
    """A pending proposal of a protein target for that Sunday."""
    target = protein_target(before=120)
    return await add_nutrition_proposal(sessionmaker, who.id, [target], review_date=sunday)


async def _waiting_program(sessionmaker: Sessions, who: Account, sunday: date) -> int:
    """A pending proposal for that Sunday to the user's new active program, about which no rule has
    anything to say."""
    async with sessionmaker.begin() as session:
        planned, _ = await add_program(session, who.id, program([ex(SQUAT, 1, 1, 1)]))
    changes = [sets_change(SQUAT, 1, 2)]
    return await add_proposal(
        sessionmaker, who.id, planned, changes, [volume_reason()], review_date=sunday
    )


async def _proposals(sessionmaker: Sessions, who: Account) -> list[Proposal]:
    async with sessionmaker() as session:
        rows = await session.scalars(
            select(Proposal).where(Proposal.user_id == who.id).order_by(Proposal.id)
        )
        return list(rows)


def _columns(row: Proposal | NutritionProfile) -> dict[str, Any]:
    return {column.name: getattr(row, column.name) for column in row.__table__.columns}


async def _profile(sessionmaker: Sessions, who: Account) -> dict[str, Any]:
    async with sessionmaker() as session:
        row = await session.get(NutritionProfile, who.id)
    assert row is not None
    return _columns(row)


async def _state(sessionmaker: Sessions, who: Account) -> object:
    """The user's proposals and their profile, column by column."""
    rows = [_columns(row) for row in await _proposals(sessionmaker, who)]
    return rows, await _profile(sessionmaker, who)


def _asked(row: Proposal) -> list[tuple[int | None, int]]:
    return [(entry["change"]["before"], entry["change"]["after"]) for entry in row.payload]


# ---------------------------------------------------------------- what a review leaves


async def test_a_review_makes_one_pending_proposal(
    sessionmaker: Sessions, integration_settings: Settings, alice: Account, bob: Account
) -> None:
    """Last Sunday's proposal expires and makes room for this one, and no target changes by either.
    The log line holds ids and counts: no target, no weight and no estimate."""
    last_week = await _waiting(sessionmaker, alice)
    await _waiting(sessionmaker, bob)
    profile, bobs = await _profile(sessionmaker, alice), await _state(sessionmaker, bob)
    async with sessionmaker.begin() as session:  # she is on the scale again before the job runs
        await BodyMeasurementRepository(session, alice.id).put_sample(
            MeasurementKind.WEIGHT,
            datetime.combine(SUNDAY + timedelta(1), time(0, 5), LOS_ANGELES),
            D("90.00"),
            MeasurementSource.MANUAL,
        )

    with capture_logs() as logs:
        ctx = _ctx(sessionmaker, integration_settings)
        assert await review_nutrition(ctx, alice.id, SUNDAY) == "proposed"

    expired, made = await _proposals(sessionmaker, alice)
    assert (expired.id, expired.status, expired.decided_at) == (last_week, "expired", NOW)
    assert (made.kind, made.source, made.status) == ("nutrition", "rules", "pending")
    assert (made.review_date, made.decided_at, made.applied_changes) == (SUNDAY, None, None)
    assert made.payload == [
        {
            "change": {"type": "kcal_target_changed", "before": 2400, "after": 2250},
            "reason": 0,
            "minor": False,
        },
        {
            "change": {"type": "protein_target_changed", "before": 120, "after": 130},
            "reason": 1,
            "minor": False,
        },
    ]
    async with sessionmaker() as session:
        goal = await session.scalar(
            select(Goal.id).where(Goal.user_id == alice.id, Goal.active, Goal.kind == "weight")
        )
    assert made.reasons == [
        {
            "rule": "energy_target",
            "atomic": False,
            "goal_id": goal,
            "goal_kg": 75.0,
            "goal_date": None,
            "trend_kg": 80.0,
            "weight_kg": 81.0,
            "bmr_kcal": 1765.0,
            "tdee_kcal": 2500.0,
            "mean_intake_kcal": 2500.0,
            "aimed_kcal": 2060.0,
            "planned_kg_per_week": -0.23,
            "limits": ["step"],
        },
        {
            "rule": "protein_target",
            "atomic": False,
            "trend_kg": 80.0,
            "weight_kg": 80.0,
            "low_g": 128.0,
            "high_g": 176.0,
        },
    ]
    assert await _profile(sessionmaker, alice) == profile
    assert await _state(sessionmaker, bob) == bobs
    assert logs == [
        {
            "event": "nutrition_review",
            "log_level": "info",
            "user_id": alice.id,
            "review_date": "2026-12-13",
            "outcome": "proposed",
            "proposal_id": made.id,
            "changes": 2,
            "expired": 1,
        }
    ]


async def test_the_numbers_are_the_ones_the_user_sees_that_evening(
    sessionmaker: Sessions, integration_settings: Settings, alice: Account, bob: Account
) -> None:
    """The BMR that no target lies below is the one of the profile, and the estimate the one of
    `/tdee` (ADR 0046). Sunday 20:37 in Los Angeles."""
    evening = datetime(2026, 12, 14, 4, 37, tzinfo=UTC)
    ctx = _ctx(sessionmaker, integration_settings, evening)
    assert await review_nutrition(ctx, alice.id, SUNDAY) == "proposed"
    app = create_app(integration_settings)
    app.state.clock = lambda: evening
    async with LifespanManager(app), signed_in(app, alice) as api:
        answers = [
            (await api.get(path)).json()
            for path in ("/v1/proposals", "/v1/nutrition/profile", "/v1/nutrition/tdee")
        ]
    (made,), profile, tdee = answers[0]["items"], answers[1], answers[2]
    assert (made["status"], made["stale"]) == ("pending", False)
    reason = made["reasons"][0]
    assert reason["bmr_kcal"] == profile["bmr_kcal"] == 1765.0
    assert (reason["tdee_kcal"], reason["trend_kg"]) == (tdee["tdee_kcal"], tdee["trend_kg"])
    assert (tdee["as_of"], tdee["tdee_kcal"]) == ("2026-12-12", 2500.0)


@pytest.mark.parametrize(
    ("job", "outcome", "of_program", "of_targets"),
    [
        pytest.param(review_nutrition, "proposed", "pending", "expired", id="of the targets"),
        pytest.param(review_program, "nothing", "expired", "pending", id="of the program"),
    ],
)
async def test_a_review_expires_the_proposals_of_its_own_kind(
    sessionmaker: Sessions,
    integration_settings: Settings,
    alice: Account,
    bob: Account,
    job: Callable[..., Awaitable[str]],
    outcome: str,
    of_program: str,
    of_targets: str,
) -> None:
    """Both wait from last Sunday; the other one is the other job's."""
    ids = [await _waiting_program(sessionmaker, alice, LAST_SUNDAY)]
    ids.append(await _waiting(sessionmaker, alice))
    with capture_logs() as logs:
        assert await job(_ctx(sessionmaker, integration_settings), alice.id, SUNDAY) == outcome
    found = {row.id: row.status for row in await _proposals(sessionmaker, alice)}
    assert [found[i] for i in ids] == [of_program, of_targets]
    assert [line["expired"] for line in logs] == [1]


# ---------------------------------------------------------------- once a week


@pytest.mark.parametrize("status", ["pending", "approved", "rejected", "expired"])
async def test_targets_with_a_proposal_of_this_sunday_were_reviewed(
    sessionmaker: Sessions, integration_settings: Settings, alice: Account, status: str
) -> None:
    """Whatever became of it within the hour. The calories are still there to be asked about."""
    proposal = await _waiting(sessionmaker, alice, SUNDAY)
    async with sessionmaker.begin() as session:
        await session.execute(
            update(Proposal)
            .where(Proposal.id == proposal)
            .values(
                status=status,
                decided_at=None if status == "pending" else NOW,
                applied_changes=[0] if status == "approved" else None,
            )
        )
    before = await _state(sessionmaker, alice)
    with capture_logs() as logs:
        ctx = _ctx(sessionmaker, integration_settings)
        assert await review_nutrition(ctx, alice.id, SUNDAY) == "already_reviewed"
    assert await _state(sessionmaker, alice) == before
    assert [(line["proposal_id"], line["changes"], line["expired"]) for line in logs] == [
        (None, 0, 0)
    ]


async def test_another_user_s_or_a_program_s_proposal_is_no_review_of_the_targets(
    sessionmaker: Sessions, integration_settings: Settings, alice: Account, bob: Account
) -> None:
    await _waiting(sessionmaker, bob, SUNDAY)
    await _waiting_program(sessionmaker, alice, SUNDAY)
    ctx = _ctx(sessionmaker, integration_settings)
    assert await review_nutrition(ctx, alice.id, SUNDAY) == "proposed"


async def test_the_next_run_of_the_evening_looks_again(
    sessionmaker: Sessions, integration_settings: Settings, alice: Account
) -> None:
    """Her goal was set again between two runs; after the proposal the evening is done."""
    ctx = _ctx(sessionmaker, integration_settings)
    await _goal_ended(sessionmaker, alice)
    assert await review_nutrition(ctx, alice.id, SUNDAY) == "no_goal"
    goal = Goal(user_id=alice.id, kind=GoalKind.WEIGHT.value, target=D("75.00"), active=True)
    await add_rows(sessionmaker, goal)
    assert await review_nutrition(ctx, alice.id, SUNDAY) == "proposed"
    before = await _state(sessionmaker, alice)
    assert await review_nutrition(ctx, alice.id, SUNDAY) == "already_reviewed"
    assert await _state(sessionmaker, alice) == before


Decide = Callable[..., Awaitable[object]]


async def _approve(session: Any, user_id: int, proposal: int, now: datetime) -> object:
    return await approve(session, user_id, proposal, None, now)


async def _reject(session: Any, user_id: int, proposal: int, now: datetime) -> object:
    return await reject(session, user_id, proposal, None, now)


@pytest.mark.parametrize(
    ("decide", "outcomes", "left", "kcal_target"),
    [
        pytest.param(
            None,
            ["proposed"] * 4,
            [("expired", [(2000, 1850)])] * 3 + [("pending", [(2000, 1850)])],
            2000,
            id="never answered",
        ),
        pytest.param(
            _approve,
            ["proposed", "nothing", "nothing", "proposed"],
            [("approved", [(2000, 1850)]), ("pending", [(1850, 1700)])],
            1850,
            id="approved",
        ),
        pytest.param(
            _reject,
            ["proposed", "nothing", "nothing", "proposed"],
            [("rejected", [(2000, 1850)]), ("pending", [(2000, 1850)])],
            2000,
            id="rejected",
        ),
    ],
)
async def test_four_sundays(
    sessionmaker: Sessions,
    integration_settings: Settings,
    alice: Account,
    bob: Account,
    decide: Decide | None,
    outcomes: list[str],
    left: list[tuple[str, list[tuple[int, int]]]],
    kcal_target: int,
) -> None:
    """Bob eats and weighs the same for three weeks more, and answers on the first evening or never:
    one question waits at a time, and an answer rests it for two reviews. Only the yes moves his
    target."""
    found = []
    for week in range(4):
        sunday = SUNDAY + week * WEEK
        evening = datetime.combine(sunday, time(20, 37), TOKYO)
        ctx = _ctx(sessionmaker, integration_settings, evening)
        found.append(await review_nutrition(ctx, bob.id, sunday))
        if decide is not None and week == 0:
            (made,) = await _proposals(sessionmaker, bob)
            async with sessionmaker.begin() as session:
                await decide(session, bob.id, made.id, evening)
    assert found == outcomes
    rows = await _proposals(sessionmaker, bob)
    assert [(row.status, _asked(row)) for row in rows] == left
    assert (await _profile(sessionmaker, bob))["kcal_target"] == kcal_target


# ---------------------------------------------------------------- who gets none

Change = Callable[[Sessions, Account], Awaitable[None]]


async def _goal_ended(sessionmaker: Sessions, who: Account) -> None:
    async with sessionmaker.begin() as session:
        ended = update(Goal).where(Goal.user_id == who.id, Goal.kind == GoalKind.WEIGHT.value)
        await session.execute(ended.values(active=False))


async def _no_profile(sessionmaker: Sessions, who: Account) -> None:
    async with sessionmaker.begin() as session:
        await session.execute(delete(NutritionProfile).where(NutritionProfile.user_id == who.id))


async def _no_log(sessionmaker: Sessions, who: Account) -> None:
    async with sessionmaker.begin() as session:
        await session.execute(delete(FoodLog).where(FoodLog.user_id == who.id))


async def _maybe_under_18(sessionmaker: Sessions, who: Account) -> None:
    async with sessionmaker.begin() as session:
        profile = update(NutritionProfile).where(NutritionProfile.user_id == who.id)
        await session.execute(profile.values(birth_year=2008))


async def _logged_four_days_of_the_last_seven(sessionmaker: Sessions, who: Account) -> None:
    async with sessionmaker.begin() as session:
        days = [day(number) for number in (15, 17, 19)]
        await session.execute(
            delete(FoodLog).where(FoodLog.user_id == who.id, FoodLog.date.in_(days))
        )


async def _nothing_to_change(sessionmaker: Sessions, who: Account) -> None:
    async with sessionmaker.begin() as session:
        profile = update(NutritionProfile).where(NutritionProfile.user_id == who.id)
        await session.execute(profile.values(kcal_target=2060, protein_target_g=130))


@pytest.mark.parametrize(
    ("change", "outcome"),
    [
        pytest.param(_goal_ended, "no_goal", id="no goal"),
        pytest.param(_no_profile, "no_profile", id="no profile"),
        pytest.param(_no_log, "insufficient_data", id="no estimate"),
        pytest.param(_maybe_under_18, "nothing", id="maybe under 18"),
        pytest.param(_logged_four_days_of_the_last_seven, "nothing", id="four days of seven"),
        pytest.param(_nothing_to_change, "nothing", id="where the rule would put them"),
    ],
)
async def test_a_user_who_gets_no_proposal(
    sessionmaker: Sessions,
    integration_settings: Settings,
    alice: Account,
    bob: Account,
    change: Change,
    outcome: str,
) -> None:
    """What waited expires all the same. Bob has what she lacks. The line is the same for everybody
    who is asked nothing: it does not say whether that is an age, a log or a target (ADR 0046)."""
    waited = await _waiting(sessionmaker, alice)
    await _waiting(sessionmaker, bob)
    await change(sessionmaker, alice)
    bobs = await _state(sessionmaker, bob)
    with capture_logs() as logs:
        ctx = _ctx(sessionmaker, integration_settings)
        assert await review_nutrition(ctx, alice.id, SUNDAY) == outcome
    assert [(p.id, p.status) for p in await _proposals(sessionmaker, alice)] == [
        (waited, "expired")
    ]
    assert await _state(sessionmaker, bob) == bobs
    assert logs == [
        {
            "event": "nutrition_review",
            "log_level": "info",
            "user_id": alice.id,
            "review_date": "2026-12-13",
            "outcome": outcome,
            "proposal_id": None,
            "changes": 0,
            "expired": 1,
        }
    ]


async def test_a_deleted_account_gets_no_review(
    sessionmaker: Sessions, integration_settings: Settings, alice: Account, bob: Account
) -> None:
    """Deleted after the cron queued the job: not even what waits is written to."""
    await _waiting(sessionmaker, alice)
    before = await _state(sessionmaker, alice)
    async with sessionmaker.begin() as session:
        await UserRepository(session).mark_deleted(alice.id, NOW)
    ctx = _ctx(sessionmaker, integration_settings)
    assert await review_nutrition(ctx, alice.id, SUNDAY) == "no_user"
    assert await _state(sessionmaker, alice) == before

    async with sessionmaker.begin() as session:  # and purged
        await session.execute(delete(User).where(User.id == alice.id))
    assert await review_nutrition(ctx, alice.id, SUNDAY) == "no_user"


async def test_auto_apply_leaves_the_targets_to_the_user(
    sessionmaker: Sessions, integration_settings: Settings, alice: Account
) -> None:
    """On for the deployment and by her own choice: `auto_apply_minor` is about training."""
    await add_rows(sessionmaker, UserSettings(user_id=alice.id, auto_apply_minor=True))
    profile = await _profile(sessionmaker, alice)
    ctx = _ctx(sessionmaker, integration_settings, auto_apply=True)
    assert await review_nutrition(ctx, alice.id, SUNDAY) == "proposed"
    assert await _profile(sessionmaker, alice) == profile
    (made,) = await _proposals(sessionmaker, alice)
    assert (made.status, [entry["minor"] for entry in made.payload]) == ("pending", [False, False])


# ---------------------------------------------------------------- the worker


async def test_the_burst_worker_runs_both_reviews(
    sessionmaker: Sessions, integration_settings: Settings, alice: Account, bob: Account
) -> None:
    """Linux only: arq's `Worker.close` sends SIGUSR1. As production builds it: the registered
    functions and `startup`, the jobs queued by name with their Sunday, side by side. A try that
    fails is not tried again, so none may. No result is kept: the next hour's run can queue the
    review again."""
    last_week = await _waiting_program(sessionmaker, alice, LAST_SUNDAY)
    worker = Worker(
        functions=WorkerSettings.functions,
        on_startup=WorkerSettings.on_startup,
        on_shutdown=WorkerSettings.on_shutdown,
        redis_settings=redis_settings(integration_settings),
        ctx={"settings": integration_settings, "clock": lambda: NOW},
        burst=True,
        poll_delay=0.01,
        handle_signals=False,
    )
    pool = create_arq_redis(integration_settings)
    try:
        queue = ArqJobQueue(pool)
        assert await queue.enqueue_nutrition_review(alice.id, SUNDAY)
        assert not await queue.enqueue_nutrition_review(alice.id, SUNDAY)
        assert await queue.enqueue_program_review(alice.id, SUNDAY)
        try:
            await worker.async_run()
        finally:
            await worker.close()
        assert (worker.jobs_complete, worker.jobs_failed) == (2, 0)
        assert await queue.enqueue_nutrition_review(alice.id, SUNDAY)
    finally:
        await pool.aclose()
    expired, made = await _proposals(sessionmaker, alice)
    assert (expired.id, expired.status) == (last_week, "expired")
    assert (made.kind, made.status, made.review_date) == ("nutrition", "pending", SUNDAY)
    assert await _proposals(sessionmaker, bob) == []
