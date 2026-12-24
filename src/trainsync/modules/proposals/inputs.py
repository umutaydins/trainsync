"""What a weekly review reads of one user (P9.5, ADR 0045), and a draft (P9.7, ADR 0047): the one
place where the rules' values come from the database. Every read is a method of the repository that
owns the table and is the user's (ADR 0035). Nothing is locked: `base_version` says which content
was read.

The sessions and the check-ins are those of the 28 local days that end on the review's Sunday, or
on the day a draft is asked for, the sessions bounded by the instants of the local midnights
(ADR 0038): a workout late on Sunday evening is in, also where it is Monday in UTC.
"""

from collections.abc import Iterable
from datetime import date, timedelta
from itertools import groupby
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.body.keys import round_value
from trainsync.modules.body.models import MeasurementKind
from trainsync.modules.body.repository import BodyMeasurementRepository
from trainsync.modules.body.trend import ema, trend_on
from trainsync.modules.checkin.models import CheckinStatus
from trainsync.modules.checkin.repository import CheckinRepository
from trainsync.modules.proposals.changes import stored_changes, stored_reasons
from trainsync.modules.proposals.models import Proposal, ProposalStatus
from trainsync.modules.proposals.repository import ProposalRepository
from trainsync.modules.proposals.rules.values import (
    Lift,
    LoggedSet,
    PastProposal,
    Review,
    Session,
    StrengthGoal,
    Version,
    WeightGoal,
)
from trainsync.modules.stats.goals import GoalRepository
from trainsync.modules.stats.models import GoalKind
from trainsync.modules.stats.periods import Window
from trainsync.modules.training.models import Equipment, Exercise, MovementPattern, Muscle
from trainsync.modules.training.program_snapshot import ProgramSnapshot, snapshot_of
from trainsync.modules.training.progression import Rules
from trainsync.modules.training.repository import (
    ExerciseRepository,
    ProgramRepository,
    ProgramTree,
    WorkoutRepository,
)

REVIEW_DAYS = 28
# The reviews whose proposals still matter: the three before this one.
FIRST_PAST, LAST_PAST = timedelta(weeks=3), timedelta(weeks=1)


async def read_review(
    session: AsyncSession, user_id: int, review_date: date, zone: ZoneInfo, progression: Rules
) -> Review | None:
    """The review of the user's active program on a Sunday; None without an active program.
    `zone` is the user's, `progression` the deployment's increments."""
    return await _read(session, user_id, review_date, zone, progression, for_draft=False)


async def read_for_draft(
    session: AsyncSession, user_id: int, today: date, zone: ZoneInfo, progression: Rules
) -> Review | None:
    """What a draft that is asked for today is judged against: a review of this day, with two
    differences. Its past goes up to the day, or a draft on a Monday would give back the set that
    Sunday's deload took. And `lifts` has the exercises of the older versions too, whose sets were
    planned a week ago."""
    return await _read(session, user_id, today, zone, progression, for_draft=True)


async def _read(
    session: AsyncSession,
    user_id: int,
    review_date: date,
    zone: ZoneInfo,
    progression: Rules,
    *,
    for_draft: bool,
) -> Review | None:
    programs = ProgramRepository(session, user_id)
    active = await programs.active()
    tree = None if active is None else await programs.tree(active.id)
    if tree is None:
        return None
    window = Window(review_date - timedelta(days=REVIEW_DAYS - 1), review_date)
    start, _ = window.bounds(zone)
    content = snapshot_of(tree.program, tree.days)
    versions = [
        Version(
            written_at=v.created_at,
            written_on=v.created_at.astimezone(zone).date(),
            content=ProgramSnapshot.model_validate(v.snapshot),
        )
        for v in await programs.versions_since(tree.program.id, start)
    ]
    checkins = await CheckinRepository(session, user_id).between(window.start, window.end)
    past = await ProposalRepository(session, user_id).of_reviews(
        tree.program.id,
        review_date - FIRST_PAST,
        review_date if for_draft else review_date - LAST_PAST,
    )
    goals = await GoalRepository(session, user_id).list(active=True)
    weight = next((g for g in goals if g.kind == GoalKind.WEIGHT), None)
    days = (
        []
        if weight is None
        else await BodyMeasurementRepository(session, user_id).daily(
            MeasurementKind.WEIGHT, zone, end=review_date
        )
    )
    trend = trend_on(ema(days), review_date)
    return Review(
        review_date=review_date,
        program_id=tree.program.id,
        base_version=tree.program.current_version,
        content=content,
        versions=tuple(versions),
        lifts=await _lifts(
            session, user_id, [content, *(v.content for v in versions)] if for_draft else [content]
        ),
        sessions=await _sessions(session, user_id, window, zone, tree),
        checkins={c.date: CheckinStatus(c.status) for c in checkins},
        past=tuple(_past(row) for row in past),
        progression=progression,
        weight_goal=None if weight is None else WeightGoal(weight.id, weight.target),
        trend_kg=None if trend is None else round_value(trend),
        # Only an e1RM goal names an exercise (`ck_goals_exercise`); the oldest of several.
        strength_goal=next(
            (StrengthGoal(g.id, g.exercise_id) for g in goals if g.exercise_id is not None), None
        ),
    )


async def _lifts(
    session: AsyncSession, user_id: int, contents: Iterable[ProgramSnapshot]
) -> dict[int, Lift]:
    """Every exercise with a movement pattern that the user can see, which the generator and the
    variations pick from, and those without one that these contents plan."""
    exercises = ExerciseRepository(session, user_id)
    planned = {e.exercise_id for content in contents for day in content.days for e in day.exercises}
    rows = [*await exercises.with_pattern(), *(await exercises.by_ids(sorted(planned))).values()]
    return {row.id: _lift(row) for row in rows}


def _lift(row: Exercise) -> Lift:
    return Lift(
        id=row.id,
        slug=row.slug,
        name=row.name,
        equipment=Equipment(row.equipment),
        movement_pattern=MovementPattern(row.movement_pattern) if row.movement_pattern else None,
        primary_muscle=Muscle(row.primary_muscle),
        is_custom=row.is_custom,
    )


async def _sessions(
    session: AsyncSession, user_id: int, window: Window, zone: ZoneInfo, tree: ProgramTree
) -> tuple[Session, ...]:
    """Every workout of the window with a logged set, of either source, oldest first."""
    start, end = window.bounds(zone)
    logged = await WorkoutRepository(session, user_id).exercise_history(
        None, before=end, since=start
    )
    place = {day.id: index for index, (day, _) in enumerate(tree.days)}
    found = []
    for _, group in groupby(logged, key=lambda pair: pair[0].id):
        rows = list(group)
        workout = rows[0][0]
        followed = workout.program_day_id
        found.append(
            Session(
                started_at=workout.started_at,
                day=workout.started_at.astimezone(zone).date(),
                day_index=None if followed is None else place.get(followed),
                sets=tuple(
                    LoggedSet(
                        session=row.workout_id,
                        exercise_id=row.exercise_id,
                        reps=row.reps,
                        weight_kg=row.weight_kg,
                        is_warmup=row.is_warmup,
                        rpe=row.rpe,
                    )
                    for _, row in rows
                ),
                ended=workout.ended_at is not None,
            )
        )
    return tuple(found)


def _past(row: Proposal) -> PastProposal:
    return PastProposal(
        id=row.id,
        status=ProposalStatus(row.status),
        decided_at=row.decided_at,
        changes=tuple(stored_changes(row.payload)),
        reasons=tuple(stored_reasons(row.reasons)),
        applied=frozenset(row.applied_changes or ()),
    )
