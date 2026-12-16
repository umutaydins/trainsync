"""P9.6, ADR 0046: what a weekly nutrition review reads from the database (`nutrition/inputs.py`).

Two users throughout (ADR 0035) whose every value differs, far apart: Alice lives in Tokyo (UTC+9),
Bob in Los Angeles (UTC-8 in December). The review is of Sunday 13 December 2026, which is day 22:
days are numbered as in `test_tdee.py`, where day 1 is the 22nd of November. Invented users and
values only.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import create_user
from tests.support.lifters import SQUAT, add_program, add_rows
from tests.support.proposals import SUNDAY, add_proposal, sets_change, volume_reason
from tests.support.reviews import ex, program
from tests.support.stats_data import Seeder
from trainsync.modules.body.models import BodyMeasurement, MeasurementKind, MeasurementSource
from trainsync.modules.body.repository import BodyMeasurementRepository
from trainsync.modules.nutrition.models import FoodLog, NutritionProfile, Sex
from trainsync.modules.proposals.models import Proposal, ProposalStatus
from trainsync.modules.proposals.nutrition.changes import (
    KcalTargetChanged,
    ProposedTarget,
    ProteinTargetChanged,
)
from trainsync.modules.proposals.nutrition.inputs import Missing, read_targets
from trainsync.modules.proposals.nutrition.targets import (
    Answer,
    TargetReview,
    WeightGoal,
    propose,
)
from trainsync.modules.stats.models import Goal, GoalKind

D = Decimal
WEEK = timedelta(weeks=1)
TOKYO, LOS_ANGELES = ZoneInfo("Asia/Tokyo"), ZoneInfo("America/Los_Angeles")

type Sessions = async_sessionmaker[AsyncSession]


def day(number: int) -> date:
    return SUNDAY + timedelta(days=number - 22)


async def _store(
    sessionmaker: Sessions,
    email: str,
    zone: ZoneInfo,
    profile: NutritionProfile,
    kcal: Mapping[int, int],
    kg: Mapping[int, float],
    weighed_at: Sequence[tuple[datetime, str]],
    goal: Goal,
) -> int:
    """A user with a meal and a weight a day (at noon), weights at other hours, and a goal beside
    the ones that are not the active weight goal."""
    user_id = (await create_user(sessionmaker, email, timezone=zone.key)).id
    async with sessionmaker.begin() as session:
        seeder = Seeder(session, user_id, zone=zone)
        for number, eaten in kcal.items():  # a food of 100 kcal per 100 g
            await seeder.meal(day(number), kcal_100g=100, grams=eaten)
        for number, value in kg.items():
            seeder.weight(day(number), value)
        for at, sample in weighed_at:
            await BodyMeasurementRepository(session, user_id).put_sample(
                MeasurementKind.WEIGHT, at, D(sample), MeasurementSource.MANUAL
            )
        profile.user_id = user_id
        session.add(profile)
    ended = Goal(kind=GoalKind.WEIGHT.value, target=D("66.60"), active=False)
    other = Goal(kind=GoalKind.BODY_FAT_PCT.value, target=D("12.00"), active=True)
    for row in (ended, other, goal):  # one flush each, so their ids have this order
        row.user_id = user_id
        await add_rows(sessionmaker, row)
    return user_id


# Alice: the six weeks of `test_tdee.py`, an estimate of 2522.2 with 2400 a day in the latest three.
# On the Sunday she ate 4000, which no number here counts.
WEEKS = (3000, 2400, 2700, 2100, 2850, 2250)
ALICE_KCAL = {n: WEEKS[(n + 20) // 7] for n in range(-20, 22)} | {22: 4000}
# 80.00 kg, but 81.00 on day -30 and 79.00 on the next: a trend of 80.00, 80.10, 79.99, and 80.00
# again long before the estimate reads a weight.
ALICE_KG = dict.fromkeys(range(-32, 22), 80.0) | {-30: 81.0, -29: 79.0}
ALICE_WEIGHED = [
    (datetime(2026, 12, 13, 7, 0, tzinfo=TOKYO), "81.30"),  # the Saturday in UTC
    (datetime(2026, 12, 14, 7, 0, tzinfo=TOKYO), "90.00"),  # the Sunday in UTC
]


@pytest.fixture
async def alice(sessionmaker: Sessions) -> int:
    return await _store(
        sessionmaker,
        "alice@example.com",
        TOKYO,
        NutritionProfile(
            sex="male",
            birth_year=1991,
            height_cm=D("180.0"),
            activity_baseline="light",
            kcal_target=2400,
            protein_target_g=120,
        ),
        ALICE_KCAL,
        ALICE_KG,
        ALICE_WEIGHED,
        Goal(
            kind=GoalKind.WEIGHT.value,
            target=D("75.00"),
            active=True,
            # 05:00 on day -30 in Tokyo, day -31 in UTC
            created_at=datetime.combine(day(-30), time(5), TOKYO),
        ),
    )


# Bob: three weeks from 62.00 to 61.00 kg by 0.05 a day. 1500 kcal on every day that counts: day 4
# is a part of a day, and of the last seven, 15 to 21, day 15 is one and day 18 has no entry. So 18
# of 21 days are logged: 1500 + 0.05 x 7700 = 1885. His trend weight is 61.40 (`test_tdee.py`), his
# BMR from it 1353.0, and a logged day 1082.4.
BOB_KCAL = {n: 1500 for n in range(1, 22) if n != 18} | {4: 600, 15: 1082, 22: 4000}
BOB_KG = {n: 62.0 - 0.05 * (n - 1) for n in range(1, 21)}
BOB_WEIGHED = [
    (datetime(2026, 12, 12, 21, 0, tzinfo=LOS_ANGELES), "61.00"),  # the Sunday in UTC
    (datetime(2026, 12, 13, 19, 0, tzinfo=LOS_ANGELES), "60.50"),  # the Monday in UTC
    (datetime(2026, 12, 14, 9, 0, tzinfo=LOS_ANGELES), "50.00"),
]


@pytest.fixture
async def bob(sessionmaker: Sessions) -> int:
    return await _store(
        sessionmaker,
        "bob@example.com",
        LOS_ANGELES,
        NutritionProfile(
            sex="female", birth_year=1996, height_cm=D("168.0"), activity_baseline="light"
        ),
        BOB_KCAL,
        BOB_KG,
        BOB_WEIGHED,
        Goal(
            kind=GoalKind.WEIGHT.value,
            target=D("58.00"),
            target_date=date(2027, 3, 14),
            active=True,
            # 21:00 on day 2 in Los Angeles, day 3 in UTC
            created_at=datetime.combine(day(2), time(21), LOS_ANGELES),
        ),
    )


async def _read(
    sessionmaker: Sessions, user_id: int, zone: ZoneInfo, sunday: date = SUNDAY
) -> TargetReview | Missing:
    async with sessionmaker() as session:
        return await read_targets(session, user_id, sunday, zone)


async def _goal_of(sessionmaker: Sessions, user_id: int) -> int:
    async with sessionmaker() as session:
        rows = await session.execute(
            Goal.__table__.select().where(
                Goal.user_id == user_id, Goal.kind == GoalKind.WEIGHT.value, Goal.active
            )
        )
        return int(rows.one().id)


async def test_a_review_holds_the_user_s_own_numbers(
    sessionmaker: Sessions, alice: int, bob: int
) -> None:
    assert await _read(sessionmaker, alice, TOKYO) == TargetReview(
        review_date=SUNDAY,
        sex=Sex.MALE,
        birth_year=1991,
        height_cm=D("180.0"),
        kcal_target=2400,
        protein_target_g=120,
        goal=WeightGoal(await _goal_of(sessionmaker, alice), D("75.00"), None, D("80.10")),
        trend_kg=D("80.00"),
        latest_kg=D("81.30"),
        tdee_kcal=D("2522.2"),
        mean_intake_kcal=D("2400.0"),
        logged_days=7,
        answers=(),
    )
    # The trend on day 2: 62.00 + 0.1 x (61.95 - 62.00).
    assert await _read(sessionmaker, bob, LOS_ANGELES) == TargetReview(
        review_date=SUNDAY,
        sex=Sex.FEMALE,
        birth_year=1996,
        height_cm=D("168.0"),
        kcal_target=None,
        protein_target_g=None,
        goal=WeightGoal(
            await _goal_of(sessionmaker, bob), D("58.00"), date(2027, 3, 14), D("61.995")
        ),
        trend_kg=D("61.40"),
        latest_kg=D("60.50"),
        tdee_kcal=D("1885.0"),
        mean_intake_kcal=D("1500.0"),
        logged_days=5,
        answers=(),
    )


async def test_from_the_rows_to_the_proposed_targets(
    sessionmaker: Sessions, alice: int, bob: int
) -> None:
    """Alice: the goal asks for 2522.2 - 5.5 x 80 = 2082.2, one step from 2400 is 2250; her BMR from
    81.30 kg is 813 + 1125 - 175 + 5 = 1768. 1.6 x 80 = 128 g.
    Bob: 3.4 kg in 91 days is 287.7 kcal a day: 1597.3, within a step of the 1500 he eats, and 1590
    in tens. 1.6 x 61.40 = 98.2 g."""
    found = {}
    for name, user_id, zone in (("alice", alice, TOKYO), ("bob", bob, LOS_ANGELES)):
        review = await _read(sessionmaker, user_id, zone)
        assert isinstance(review, TargetReview)
        found[name] = [
            (target.change.before, target.change.after, target.reason.model_dump(mode="json"))
            for target in propose(review)
        ]
    (kcal, protein), (bob_kcal, bob_protein) = found["alice"], found["bob"]
    assert (kcal[:2], protein[:2]) == ((2400, 2250), (120, 130))
    assert (kcal[2]["aimed_kcal"], kcal[2]["bmr_kcal"], kcal[2]["weight_kg"]) == (
        2082.2,
        1768.0,
        81.3,
    )
    assert (bob_kcal[:2], bob_protein[:2]) == ((None, 1590), (None, 100))
    assert (bob_kcal[2]["aimed_kcal"], bob_kcal[2]["bmr_kcal"]) == (1597.3, 1353.0)
    assert (bob_kcal[2]["weight_kg"], bob_kcal[2]["limits"]) == (61.4, [])


@pytest.mark.parametrize(
    ("lacks", "missing"),
    [
        ("profile", Missing.NO_PROFILE),
        ("active weight goal", Missing.NO_GOAL),
        ("log", Missing.INSUFFICIENT_DATA),
        ("weights", Missing.INSUFFICIENT_DATA),
    ],
)
async def test_what_a_user_lacks_is_named_and_not_taken_from_another(
    sessionmaker: Sessions, alice: int, bob: int, lacks: str, missing: Missing
) -> None:
    """Bob has all that Alice lacks. She keeps an active goal of another kind."""
    async with sessionmaker.begin() as session:
        if lacks == "profile":
            await session.execute(delete(NutritionProfile).where(NutritionProfile.user_id == alice))
        elif lacks == "active weight goal":
            await session.execute(
                update(Goal)
                .where(Goal.user_id == alice, Goal.kind == GoalKind.WEIGHT.value)
                .values(active=False)
            )
        elif lacks == "log":
            await session.execute(delete(FoodLog).where(FoodLog.user_id == alice))
        else:
            await session.execute(delete(BodyMeasurement).where(BodyMeasurement.user_id == alice))
    assert await _read(sessionmaker, alice, TOKYO) == missing
    assert isinstance(await _read(sessionmaker, bob, LOS_ANGELES), TargetReview)


KCAL = KcalTargetChanged(type="kcal_target_changed", before=2550, after=2400)
PROTEIN = ProteinTargetChanged(type="protein_target_changed", before=100, after=120)


async def _proposed(
    sessionmaker: Sessions,
    user_id: int,
    sunday: date,
    status: ProposalStatus,
    *changes: KcalTargetChanged | ProteinTargetChanged,
    applied: Sequence[int] | None = None,
) -> None:
    """A nutrition proposal of that Sunday as the database holds it; its reasons are not read."""
    waits = status is ProposalStatus.PENDING
    await add_rows(
        sessionmaker,
        Proposal(
            user_id=user_id,
            kind="nutrition",
            source="rules",
            status=status.value,
            payload=[
                ProposedTarget(change=change, reason=place, minor=False).model_dump(mode="json")
                for place, change in enumerate(changes)
            ],
            reasons=[{"rule": "energy_target"}],
            review_date=sunday,
            applied_changes=None if applied is None else list(applied),
            decided_at=None if waits else datetime.combine(sunday + WEEK, time(12), UTC),
        ),
    )


async def test_the_answers_are_the_user_s_to_the_last_two_reviews(
    sessionmaker: Sessions, alice: int, bob: int
) -> None:
    """A change left out of an approval is a no. What expired, and a program's proposal, is none."""
    approved, rejected = ProposalStatus.APPROVED, ProposalStatus.REJECTED
    one, two, three = SUNDAY - WEEK, SUNDAY - 2 * WEEK, SUNDAY - 3 * WEEK
    await _proposed(sessionmaker, alice, three, rejected, KCAL)
    await _proposed(sessionmaker, alice, two, approved, KCAL, PROTEIN, applied=[0])
    await _proposed(sessionmaker, alice, one, ProposalStatus.EXPIRED, KCAL)
    await _proposed(sessionmaker, bob, two, approved, PROTEIN, KCAL, applied=[0, 1])
    await _proposed(sessionmaker, bob, one, rejected, PROTEIN)
    async with sessionmaker.begin() as session:
        planned, _ = await add_program(session, alice, program([ex(SQUAT, 3, 5, 8)]))
    await add_proposal(
        sessionmaker, alice, planned, [sets_change(SQUAT, 3, 4)], [volume_reason()], review_date=one
    )
    async with sessionmaker.begin() as session:
        await session.execute(
            update(Proposal)
            .where(Proposal.program_id == planned)
            .values(status="rejected", decided_at=datetime(2026, 12, 8, tzinfo=UTC))
        )

    found = [
        await _read(sessionmaker, user_id, zone)
        for user_id, zone in ((alice, TOKYO), (bob, LOS_ANGELES))
    ]
    assert [review.answers for review in found if isinstance(review, TargetReview)] == [
        (
            Answer(two, "kcal_target_changed", approved=True),
            Answer(two, "protein_target_changed", approved=False),
        ),
        (
            Answer(two, "protein_target_changed", approved=True),
            Answer(two, "kcal_target_changed", approved=True),
            Answer(one, "protein_target_changed", approved=False),
        ),
    ]
