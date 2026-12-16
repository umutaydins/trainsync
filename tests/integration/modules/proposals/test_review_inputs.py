"""P9.5, ADR 0045 (A26 of docs/log/P9.5-brief.md): what a weekly review reads from the database.

Two users throughout (ADR 0035), far apart: Alice lives in Los Angeles (UTC-8 in December), Bob in
Tokyo (UTC+9). The review is of Sunday 13 December 2026, its 28 days start on Monday 16 November.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import create_user
from tests.support.proposals import SUNDAY
from tests.support.reviews import ID, ex, program
from trainsync.modules.body.keys import day_entry_values
from trainsync.modules.body.models import BodyMeasurement, MeasurementKind, MeasurementSource
from trainsync.modules.checkin.models import CheckinStatus, DailyCheckin
from trainsync.modules.proposals.approval import approve
from trainsync.modules.proposals.build import build
from trainsync.modules.proposals.changes import (
    LowAdherenceReason,
    ProposedChange,
    VolumeRebalanceReason,
)
from trainsync.modules.proposals.inputs import read_review
from trainsync.modules.proposals.models import Proposal, ProposalStatus
from trainsync.modules.proposals.repository import ProposalRepository
from trainsync.modules.proposals.rules import evaluate
from trainsync.modules.proposals.rules.values import Review, StrengthGoal, WeightGoal
from trainsync.modules.stats.models import Goal, GoalKind
from trainsync.modules.training.models import (
    ChangeSource,
    Equipment,
    Exercise,
    MovementPattern,
    Muscle,
    Program,
    ProgramDay,
    ProgramExercise,
    ProgramVersion,
    Workout,
    WorkoutSet,
    WorkoutSource,
)
from trainsync.modules.training.program_diff import SetsChanged
from trainsync.modules.training.program_snapshot import ProgramSnapshot, snapshot_of
from trainsync.modules.training.progression import Rules
from trainsync.modules.training.repository import ProgramRepository

LOS_ANGELES, TOKYO = ZoneInfo("America/Los_Angeles"), ZoneInfo("Asia/Tokyo")
SQUAT, BENCH = ID["back-squat"], ID["bench-press"]
D = Decimal
RULES = Rules(increment_kg=D("1.25"))
MONDAY = date(2026, 11, 16)  # the first of the 28 days

Sessions = async_sessionmaker[AsyncSession]


@dataclass(frozen=True)
class Lifter:
    """A user with an active program of two days, and the rows of it."""

    id: int
    zone: ZoneInfo
    program: int
    days: list[int]


async def _program(
    session: AsyncSession, user_id: int, content: ProgramSnapshot, *, active: bool = True
) -> tuple[int, list[int]]:
    """A program with this content, as the routes make one; its id and its days'."""
    row = Program(
        name=content.name,
        goal=content.goal.value,
        days_per_week=len(content.days),
        weeks=content.weeks,
        active=active,
    )
    days = [
        (
            ProgramDay(day_index=index, name=day.name),
            [ProgramExercise(**e.model_dump()) for e in day.exercises],
        )
        for index, day in enumerate(content.days)
    ]
    await ProgramRepository(session, user_id).add(row, days)
    return row.id, [day.id for day, _ in days]


async def _lifter(sessionmaker: Sessions, email: str, zone: ZoneInfo, kg: float) -> Lifter:
    """An older program first, then the active one: a squat day and a bench press day."""
    user = await create_user(sessionmaker, email, timezone=zone.key)
    async with sessionmaker.begin() as session:
        await _program(session, user.id, program([ex(SQUAT, 1, 1, 1)]), active=False)
        content = program([ex(SQUAT, 3, 5, 8, kg)], [ex(BENCH, 5, 5, 5, kg)])
        made, days = await _program(session, user.id, content)
    await _dated(sessionmaker, made, datetime(2026, 11, 1, 12, tzinfo=UTC))
    return Lifter(user.id, zone, made, days)


async def _dated(sessionmaker: Sessions, program_id: int, *times: datetime) -> None:
    """Versions 1, 2, … of the program written at these times."""
    async with sessionmaker.begin() as session:
        for number, at in enumerate(times, start=1):
            await session.execute(
                update(ProgramVersion)
                .where(ProgramVersion.program_id == program_id, ProgramVersion.version == number)
                .values(created_at=at)
            )


@pytest.fixture
async def alice(sessionmaker: Sessions) -> Lifter:
    return await _lifter(sessionmaker, "alice@example.com", LOS_ANGELES, 60)


@pytest.fixture
async def bob(sessionmaker: Sessions) -> Lifter:
    return await _lifter(sessionmaker, "bob@example.com", TOKYO, 50)


async def _trained(
    sessionmaker: Sessions,
    who: Lifter,
    at: datetime,
    exercise_id: int,
    kg: float,
    *reps: int,
    day_id: int | None = None,
    rpe: float | None = None,
    warmup: bool = False,
    source: WorkoutSource = WorkoutSource.APP,
    ended: bool = True,
) -> int:
    """A workout with sets of one exercise, or with none; its id."""
    async with sessionmaker.begin() as session:
        workout = Workout(
            user_id=who.id,
            client_id=uuid.uuid4(),
            started_at=at,
            ended_at=at + timedelta(hours=1) if ended else None,
            program_day_id=day_id,
            source=source.value,
        )
        session.add(workout)
        await session.flush()
        session.add_all(
            WorkoutSet(
                user_id=who.id,
                client_id=uuid.uuid4(),
                workout_id=workout.id,
                exercise_id=exercise_id,
                set_index=index,
                reps=count,
                weight_kg=D(str(kg)),
                rpe=None if rpe is None else D(str(rpe)),
                is_warmup=warmup,
                completed_at=at,
            )
            for index, count in enumerate(reps)
        )
        return workout.id


async def _add(sessionmaker: Sessions, *rows: object) -> None:
    async with sessionmaker.begin() as session:
        session.add_all(rows)


async def _read(sessionmaker: Sessions, who: Lifter, sunday: date = SUNDAY) -> Review:
    async with sessionmaker() as session:
        found = await read_review(session, who.id, sunday, who.zone, RULES)
    assert found is not None
    return found


def _lifted(made: Review) -> list[tuple[date, float]]:
    """The local day and the weight of each session's first set."""
    return [(s.day, float(s.sets[0].weight_kg)) for s in made.sessions]


# ---------------------------------------------------------------- whose rows, and which


async def test_a_review_holds_the_user_s_own_program(
    sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    for who, kg in ((alice, 60), (bob, 50)):
        made = await _read(sessionmaker, who)
        assert (made.review_date, made.program_id, made.base_version) == (SUNDAY, who.program, 1)
        assert made.content == program([ex(SQUAT, 3, 5, 8, kg)], [ex(BENCH, 5, 5, 5, kg)])
        assert [v.content for v in made.versions] == [made.content]
        assert made.progression == RULES


async def test_no_active_program_is_no_review(
    sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    async with sessionmaker.begin() as session:
        await session.execute(
            update(Program).where(Program.user_id == alice.id).values(active=False)
        )
    async with sessionmaker() as session:
        assert await read_review(session, alice.id, SUNDAY, LOS_ANGELES, RULES) is None
    assert (await _read(sessionmaker, bob)).program_id == bob.program


@pytest.mark.parametrize("name", ["alice", "bob"])
async def test_the_sessions_are_those_of_the_user_s_28_local_days(
    sessionmaker: Sessions, alice: Lifter, bob: Lifter, name: str
) -> None:
    """Both edges from both sides. In UTC Alice's Sunday ends on Monday at 08:00, and Bob's first
    Monday begins on Sunday at 15:00: UTC days would move the one or the other."""
    who, other = (alice, bob) if name == "alice" else (bob, alice)
    minute = timedelta(minutes=1)
    starts = datetime.combine(MONDAY, time(), who.zone).astimezone(UTC)
    ends = datetime.combine(SUNDAY + timedelta(days=1), time(), who.zone).astimezone(UTC)
    for kg, at in ((1, starts - minute), (2, starts), (3, ends - minute), (4, ends)):
        await _trained(sessionmaker, who, at, SQUAT, kg, 5)
    await _trained(sessionmaker, other, starts + timedelta(days=9), SQUAT, 9, 5)
    assert (starts.date(), (ends - minute).date()) == (
        (MONDAY, date(2026, 12, 14)) if name == "alice" else (date(2026, 11, 15), SUNDAY)
    )

    made = await _read(sessionmaker, who)
    assert _lifted(made) == [(MONDAY, 2.0), (SUNDAY, 3.0)]
    assert [s.started_at for s in made.sessions] == [starts, ends - minute]


async def test_what_a_session_says(sessionmaker: Sessions, alice: Lifter) -> None:
    """Its day of the active program, by place; none for a free workout and for another program's
    day. A Hevy workout counts as any other, a workout without a set is none."""
    async with sessionmaker.begin() as session:
        _, [elsewhere] = await _program(
            session, alice.id, program([ex(SQUAT, 1, 1, 1)]), active=False
        )
    first = datetime(2026, 12, 1, 18, tzinfo=UTC)
    squat_day, bench_day = alice.days
    logged: list[tuple[int | None, WorkoutSource]] = [
        (squat_day, WorkoutSource.APP),
        (bench_day, WorkoutSource.HEVY),
        (None, WorkoutSource.APP),
        (elsewhere, WorkoutSource.APP),
    ]
    for number, (day_id, source) in enumerate(logged):
        at = first + timedelta(days=number)
        await _trained(
            sessionmaker, alice, at, BENCH, 80, 6, 5, day_id=day_id, rpe=8.5, source=source
        )
    await _trained(sessionmaker, alice, first + timedelta(days=5), BENCH, 80)
    await _trained(sessionmaker, alice, first + timedelta(days=6), BENCH, 40, 3, warmup=True)

    made = await _read(sessionmaker, alice)
    assert [s.day_index for s in made.sessions] == [0, 1, None, None, None]
    one = made.sessions[0].sets
    assert [(s.exercise_id, s.reps, s.weight_kg, s.rpe, s.is_warmup) for s in one] == [
        (BENCH, 6, D(80), D("8.5"), False),
        (BENCH, 5, D(80), D("8.5"), False),
    ]
    assert [(s.reps, s.rpe, s.is_warmup) for s in made.sessions[-1].sets] == [(3, None, True)]


async def test_a_workout_without_an_end_is_under_way_on_the_sunday_alone(
    sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    """3 x 5-8 at 80 kg. Both missed the minimum on Tuesday in a workout nobody ended, which counts,
    and on Sunday at 19:30 again: Alice's is under way (in UTC it is Monday already), Bob's has
    ended. Two misses are a deload, for Bob alone (A28)."""
    for who, ended in ((alice, False), (bob, True)):
        tuesday, sunday = (
            datetime.combine(day, time(19, 30), who.zone) for day in (date(2026, 12, 8), SUNDAY)
        )
        await _trained(sessionmaker, who, tuesday, SQUAT, 80, 5, 5, 4, ended=False)
        await _trained(sessionmaker, who, sunday, SQUAT, 80, 4, ended=ended)

    for who, ended, rules in ((alice, False, []), (bob, True, ["deload"])):
        made = await _read(sessionmaker, who)
        assert [s.ended for s in made.sessions] == [False, ended]
        assert [firing.reason.rule for firing in evaluate(made)] == rules


async def test_a_workout_under_way_makes_the_sunday_a_trained_day(
    sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    """Three days a week, none trained in the first and, with Alice's workout of Sunday evening, one
    in the second: 1 of 3 is under 60 %, and it is shown as done (A13). Bob logged nothing."""
    three = program([ex(SQUAT, 3, 5, 8, 60)], [ex(BENCH, 5, 5, 5, 60)], [ex(SQUAT, 3, 8, 12, 50)])
    november = datetime(2026, 11, 1, 12, tzinfo=UTC)
    for who in (alice, bob):
        async with sessionmaker.begin() as session:
            await ProgramRepository(session, who.id).change(
                who.program, three, source=ChangeSource.USER
            )
        await _dated(sessionmaker, who.program, november, november + timedelta(days=1))
        await _add(
            sessionmaker,
            *[
                DailyCheckin(user_id=who.id, date=day, status="skipped")
                for day in (date(2026, 12, 1), date(2026, 12, 8))
            ],
        )
    evening = datetime.combine(SUNDAY, time(19, 30), alice.zone)
    await _trained(sessionmaker, alice, evening, SQUAT, 60, 5, ended=False)

    for who, done in ((alice, [0, 1]), (bob, [0, 0])):
        [firing] = evaluate(await _read(sessionmaker, who))
        assert isinstance(firing.reason, LowAdherenceReason)
        assert [week.done for week in firing.reason.weeks] == done


async def test_the_versions_start_with_the_one_in_force(
    sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    """Versions of 1 and 8 November and of 1 December, 04:00 in UTC: still 30 November in Los
    Angeles. The second was in force when the 28 days began."""
    contents = [program([ex(SQUAT, sets, 5, 8)], [ex(BENCH, 5, 5, 5)]) for sets in (3, 4, 5)]
    async with sessionmaker.begin() as session:
        programs = ProgramRepository(session, alice.id)
        for content in contents:
            await programs.change(alice.program, content, source=ChangeSource.USER)
    written = [
        datetime(2026, 11, 1, 12, tzinfo=UTC),
        datetime(2026, 11, 2, 12, tzinfo=UTC),
        datetime(2026, 11, 8, 12, tzinfo=UTC),
        datetime(2026, 12, 1, 4, tzinfo=UTC),
    ]
    await _dated(sessionmaker, alice.program, *written)

    made = await _read(sessionmaker, alice)
    assert made.base_version == 4
    assert made.content == contents[2]
    assert [(v.written_at, v.written_on) for v in made.versions] == [
        (written[2], date(2026, 11, 8)),
        (written[3], date(2026, 11, 30)),
    ]
    assert [v.content for v in made.versions] == contents[1:]
    assert len((await _read(sessionmaker, bob)).versions) == 1


async def test_the_exercises_are_the_library_s_and_the_user_s_own(
    sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    """One's own exercises with a pattern are there to pick from, one without only when the program
    plans it; another user's never are."""

    def own(who: Lifter, slug: str, pattern: MovementPattern | None) -> Exercise:
        return Exercise(
            user_id=who.id,
            slug=slug,
            name=slug,
            primary_muscle=Muscle.BICEPS.value,
            equipment=Equipment.BAND.value,
            movement_pattern=pattern,
            is_custom=True,
        )

    with_pattern, planned, idle = (
        own(alice, "a-curl", MovementPattern.BICEPS),
        own(alice, "a-hold", None),
        own(alice, "a-walk", None),
    )
    foreign = own(bob, "b-curl", MovementPattern.BICEPS)
    await _add(sessionmaker, with_pattern, planned, idle, foreign)
    async with sessionmaker.begin() as session:
        content = program([ex(planned.id, 3, 5, 8)], [ex(BENCH, 5, 5, 5)])
        await ProgramRepository(session, alice.id).change(
            alice.program, content, source=ChangeSource.USER
        )

    lifts = (await _read(sessionmaker, alice)).lifts
    assert set(ID.values()) <= set(lifts)
    assert {i for i in lifts if i not in ID.values()} == {with_pattern.id, planned.id}
    assert (lifts[planned.id].movement_pattern, lifts[planned.id].role) == (None, None)
    assert (lifts[planned.id].primary_muscle, lifts[planned.id].equipment) == (
        Muscle.BICEPS,
        Equipment.BAND,
    )
    assert lifts[BENCH].movement_pattern is MovementPattern.HORIZONTAL_PUSH


async def test_the_check_ins_are_the_user_s_of_the_28_days(
    sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    await _add(
        sessionmaker,
        *[
            DailyCheckin(user_id=alice.id, date=day, status=status.value)
            for day, status in (
                (MONDAY - timedelta(days=1), CheckinStatus.DONE),
                (MONDAY, CheckinStatus.REST),
                (SUNDAY, CheckinStatus.SKIPPED),
                (SUNDAY + timedelta(days=1), CheckinStatus.DONE),
            )
        ],
        DailyCheckin(user_id=bob.id, date=date(2026, 12, 5), status="done"),
    )
    assert (await _read(sessionmaker, alice)).checkins == {
        MONDAY: CheckinStatus.REST,
        SUNDAY: CheckinStatus.SKIPPED,
    }


async def test_this_sunday_is_in_doubt_for_who_trained_on_one_in_the_28_days(
    sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    """Three days a week and one trained in each of the two weeks: 2 of 3 in the second with this
    Sunday. Alice trained on the first Sunday of the 28 days, Bob on the one before them (A37)."""
    three = program([ex(SQUAT, 3, 5, 8, 60)], [ex(BENCH, 5, 5, 5, 60)], [ex(SQUAT, 3, 8, 12, 50)])
    november = datetime(2026, 11, 1, 12, tzinfo=UTC)
    for who, sunday in ((alice, date(2026, 11, 22)), (bob, date(2026, 11, 15))):
        async with sessionmaker.begin() as session:
            await ProgramRepository(session, who.id).change(
                who.program, three, source=ChangeSource.USER
            )
        await _dated(sessionmaker, who.program, november, november + timedelta(days=1))
        await _add(
            sessionmaker,
            *[
                DailyCheckin(user_id=who.id, date=day, status=status)
                for day, status in (
                    (sunday, "done"),
                    (date(2026, 12, 1), "done"),
                    (date(2026, 12, 8), "done"),
                    (date(2026, 12, 9), "skipped"),
                )
            ],
        )

    for who, fires in ((alice, False), (bob, True)):
        rules = [firing.reason.rule for firing in evaluate(await _read(sessionmaker, who))]
        assert ("low_adherence" in rules) is fires


def _goal(who: Lifter, kind: GoalKind, target: int, exercise: int | None, *, active: bool) -> Goal:
    return Goal(user_id=who.id, kind=kind.value, target=target, exercise_id=exercise, active=active)


def _weighed(who: Lifter, day: date, kg: float) -> BodyMeasurement:
    kind, source = MeasurementKind.WEIGHT, MeasurementSource.MANUAL
    return BodyMeasurement(**day_entry_values(who.id, kind, day, D(str(kg)), source, who.zone))


async def test_the_goals_are_the_active_ones_and_the_trend_is_sunday_s(
    sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    """Alice's trend: 80 on the 1st, then 0.1 of the way to 81.11 on the 13th: 80.111, kept to the
    cent. Monday's 200 comes after the review."""
    rows = [
        _goal(alice, GoalKind.WEIGHT, 70, None, active=False),
        _goal(alice, GoalKind.BODY_FAT_PCT, 12, None, active=True),
        _goal(alice, GoalKind.E1RM, 150, SQUAT, active=False),
        _goal(bob, GoalKind.WEIGHT, 60, None, active=True),
        _goal(bob, GoalKind.E1RM, 90, BENCH, active=True),
        mine := _goal(alice, GoalKind.WEIGHT, 75, None, active=True),
        strong := _goal(alice, GoalKind.E1RM, 160, SQUAT, active=True),
        _goal(alice, GoalKind.E1RM, 120, BENCH, active=True),
    ]
    for row in rows:  # one flush each, so their ids have this order
        await _add(sessionmaker, row)
    await _add(
        sessionmaker,
        _weighed(alice, date(2026, 12, 1), 80),
        _weighed(alice, SUNDAY, 81.11),
        _weighed(alice, date(2026, 12, 14), 200),
        _weighed(bob, date(2026, 12, 2), 66),
    )

    made = await _read(sessionmaker, alice)
    assert (made.weight_goal, made.trend_kg) == (WeightGoal(mine.id, D(75)), D("80.11"))
    assert made.strength_goal == StrengthGoal(strong.id, SQUAT)
    assert (await _read(sessionmaker, bob)).trend_kg == D("66.00")


# ---------------------------------------------------------------- the reviews before


async def _proposed(sessionmaker: Sessions, who: Lifter, program_id: int, sunday: date) -> Proposal:
    """A rejected proposal of that Sunday, with a change and a reason."""
    change = SetsChanged(
        type="sets_changed", day_index=0, position=0, exercise_id=SQUAT, before=3, after=4
    )
    reason = VolumeRebalanceReason(
        rule="volume_rebalance", atomic=False, muscle=Muscle.QUADS, weekly_sets=3, bound=6
    )
    async with sessionmaker.begin() as session:
        row = await ProposalRepository(session, who.id).add(
            program_id=program_id,
            base_version=1,
            review_date=sunday,
            changes=[ProposedChange(change=change, reason=0, minor=False)],
            reasons=[reason],
        )
        row.status = ProposalStatus.REJECTED.value
        row.decided_at = datetime(2026, 12, 7, tzinfo=UTC)
    return row


async def test_the_past_is_the_program_s_three_reviews_before(
    sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    async with sessionmaker() as session:
        older = await session.scalar(
            select(Program.id).where(Program.user_id == alice.id, ~Program.active)
        )
    assert older is not None
    weeks_ago = [
        (await _proposed(sessionmaker, alice, alice.program, SUNDAY - timedelta(weeks=n))).id
        for n in range(5)
    ]
    await _proposed(sessionmaker, alice, older, SUNDAY - timedelta(weeks=1))
    await _proposed(sessionmaker, bob, bob.program, SUNDAY - timedelta(weeks=1))

    past = (await _read(sessionmaker, alice)).past
    assert [p.id for p in past] == weeks_ago[1:4]
    assert past[0].status is ProposalStatus.REJECTED
    assert past[0].decided_at == datetime(2026, 12, 7, tzinfo=UTC)
    assert past[0].applied == frozenset()
    assert [(c.change.type, c.reason) for c in past[0].changes] == [("sets_changed", 0)]
    assert [r.rule for r in past[0].reasons] == ["volume_rebalance"]


async def test_another_user_s_proposals_are_none_of_the_program(
    sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    """A program belongs to one user, so the read is asked for Alice's program as Bob."""
    await _proposed(sessionmaker, alice, alice.program, SUNDAY)
    async with sessionmaker() as session:
        mine = await ProposalRepository(session, alice.id).of_reviews(alice.program, SUNDAY, SUNDAY)
        his = await ProposalRepository(session, bob.id).of_reviews(alice.program, SUNDAY, SUNDAY)
    assert (len(mine), his) == (1, [])


# ---------------------------------------------------------------- from the rows to a version


async def _content(sessionmaker: Sessions, who: Lifter) -> tuple[int, ProgramSnapshot]:
    async with sessionmaker() as session:
        tree = await ProgramRepository(session, who.id).tree(who.program)
    assert tree is not None
    return tree.program.current_version, snapshot_of(tree.program, tree.days)


async def _review_and_approve(
    sessionmaker: Sessions, who: Lifter, sunday: date, at: datetime
) -> Sequence[str]:
    """What the weekly review will do, then the user's approval of all of it: the rules that fired.
    The version is dated at the approval, as the fixture's sessions are."""
    made = await _read(sessionmaker, who, sunday)
    changes, reasons = build(made.content, evaluate(made))
    if not changes:
        return []
    async with sessionmaker.begin() as session:
        row = await ProposalRepository(session, who.id).add(
            program_id=made.program_id,
            base_version=made.base_version,
            review_date=sunday,
            changes=changes,
            reasons=reasons,
        )
        approved = await approve(session, who.id, row.id, None, at)
        version = approved.proposal.applied_version
        await session.execute(
            update(ProgramVersion)
            .where(ProgramVersion.program_id == made.program_id, ProgramVersion.version == version)
            .values(created_at=at)
        )
    return [reason.rule for reason in reasons]


async def test_a_stalled_lift_from_its_rows_to_the_approved_version(
    sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    """5 x 5 at 80 kg three times (the numbers of `test_rules_exercises.py`): 4 x 8 at 72.50. The
    same sessions are answered once, and Bob, who trained as Alice did at his own weight, keeps
    his program."""
    for who, kg in ((alice, 80), (bob, 70)):
        for day, last in ((date(2026, 12, 7), 5), (date(2026, 12, 9), 5), (date(2026, 12, 11), 4)):
            at = datetime.combine(day, time(19), who.zone)
            await _trained(sessionmaker, who, at, BENCH, kg, 5, 5, 5, 5, last, day_id=who.days[1])
    bob_before = await _content(sessionmaker, bob)

    evening = datetime.combine(SUNDAY, time(21), LOS_ANGELES)
    assert await _review_and_approve(sessionmaker, alice, SUNDAY, evening) == ["stalled_lift"]
    assert await _content(sessionmaker, alice) == (
        2,
        program([ex(SQUAT, 3, 5, 8, 60)], [ex(BENCH, 4, 8, 8, 72.5)]),
    )
    next_sunday = SUNDAY + timedelta(weeks=1)
    assert await _review_and_approve(sessionmaker, alice, next_sunday, evening) == []
    assert await _content(sessionmaker, bob) == bob_before


async def test_a_regeneration_from_its_rows_to_the_approved_version(
    sessionmaker: Sessions, alice: Lifter, bob: Lifter
) -> None:
    """Two days a week and one check-in in each of the two weeks, neither of them trained: the
    whole group is approved as one version, over the real library, and stands a week later."""
    three = program([ex(SQUAT, 3, 5, 8, 60)], [ex(BENCH, 5, 5, 5, 60)], [ex(SQUAT, 3, 8, 12, 50)])
    async with sessionmaker.begin() as session:
        await ProgramRepository(session, alice.id).change(
            alice.program, three, source=ChangeSource.USER
        )
    earlier = datetime(2026, 11, 1, 12, tzinfo=UTC)
    await _dated(sessionmaker, alice.program, earlier, earlier + timedelta(days=1))
    await _add(
        sessionmaker,
        *[
            DailyCheckin(user_id=alice.id, date=day, status="skipped")
            for day in (date(2026, 12, 1), date(2026, 12, 8), SUNDAY)
        ],
    )
    made = await _read(sessionmaker, alice)
    [firing] = evaluate(made)
    assert isinstance(firing.reason, LowAdherenceReason)

    evening = datetime.combine(SUNDAY, time(21), LOS_ANGELES)
    assert await _review_and_approve(sessionmaker, alice, SUNDAY, evening) == ["low_adherence"]
    version, content = await _content(sessionmaker, alice)
    assert (version, [day.name for day in content.days]) == (3, ["Full Body A", "Full Body B"])
    assert [e.start_weight_kg for e in content.days[0].exercises if e.exercise_id == SQUAT] == [60]
    assert (await _content(sessionmaker, bob))[0] == 1
