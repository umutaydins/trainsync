"""`low_adherence`: fewer than 60 % of the planned days trained in each of the last two weeks (P9.5,
ADR 0045). It proposes the program again with a day less, or, where the generator has no template
for that many days, the same days with less in each. Pure.

What counts as a planned and a done day is the check-in module's to say (ADR 0020). The generator's
inputs are not stored with a program, so they are read off it: its equipment, its longest day, its
goal.
"""

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal

from trainsync.modules.checkin.models import CheckinStatus
from trainsync.modules.checkin.streaks import TRAINED, adherence
from trainsync.modules.proposals.changes import AdherenceWeek, LowAdherenceReason
from trainsync.modules.proposals.rules.values import Firing, Lift, Review, Version, toward
from trainsync.modules.training.engine_weights import places
from trainsync.modules.training.generator import (
    MIN_SESSION_MINUTES,
    Day,
    PlannedExercise,
    Request,
    Role,
    fit,
    generate,
)
from trainsync.modules.training.generator_templates import DEFAULT_TEMPLATE
from trainsync.modules.training.models import Progression
from trainsync.modules.training.program_snapshot import (
    ProgramSnapshot,
    SnapshotDay,
    SnapshotExercise,
)

WEEK = timedelta(weeks=1)
LOW_SHARE = Decimal("0.6")
SHORTER_BY_MINUTES = 15
MINUTES_STEP = 5


def low_adherence(review: Review) -> Firing | None:
    """Silent when a week has no check-in at all (a user who never checks in), when the program
    did not have today's number of days all the time, and for three reviews after it fired."""
    sunday, days = review.review_date, len(review.content.days)
    second = sunday - timedelta(days=6)
    first = second - WEEK
    if (
        review.answered("low_adherence")
        or not all(
            any(monday <= day < monday + WEEK for day in review.checkins)
            for monday in (first, second)
        )
        or not _same_days_since(review.versions, first)
    ):
        return None
    # A day with a workout and no check-in was trained. So may this Sunday still be, for a user who
    # trains on Sundays: the review runs before the check-in. The reason shows the days without
    # that benefit of the doubt.
    worked_out = {s.day: CheckinStatus.DONE for s in review.sessions}
    trained = {**worked_out, **review.checkins}
    in_doubt = {sunday: CheckinStatus.DONE, **trained} if _trains_on_sundays(review) else trained
    judged = adherence(in_doubt, first, sunday, days).weeks
    if not all(week.done < LOW_SHARE * week.planned for week in judged):
        return None
    fewer_days = days - 1 in DEFAULT_TEMPLATE
    reason = LowAdherenceReason(
        rule="low_adherence",
        atomic=True,
        weeks=tuple(
            AdherenceWeek(week_start=week.week_start, planned=week.planned, done=week.done)
            for week in adherence(trained, first, sunday, days).weeks
        ),
        action="fewer_days" if fewer_days else "shorter_sessions",
        days_per_week=days,
    )
    target = _with_fewer_days(review) if fewer_days else _with_shorter_days(review)
    return toward(review, reason, target)


def _trains_on_sundays(review: Review) -> bool:
    """A check-in or a workout says so for one of the three Sundays before this one."""
    earlier = {review.review_date - n * WEEK for n in (1, 2, 3)}
    return any(review.checkins.get(day) in TRAINED for day in earlier) or any(
        s.day in earlier for s in review.sessions
    )


def _same_days_since(versions: Sequence[Version], monday: date) -> bool:
    """The program existed before that Monday, with as many days as it has had ever since."""
    before = [v for v in versions if v.written_on < monday]
    since = versions[len(before) :]
    return bool(before) and len({len(v.content.days) for v in (before[-1], *since)}) == 1


def _with_fewer_days(review: Review) -> ProgramSnapshot:
    """The generator's program for one day less; the name and the weeks stay. The start weight and
    the kind of progression come from the same place of the old program, else from the first place
    that had the exercise. So no exercise that stays has another start weight: the change would
    make it the weight of the next session, and it may be months old."""
    content = review.content
    planned = [p.exercise for p in review.planned]
    longest = max(_as_generated(day, review.lifts).minutes for day in content.days)
    steps = (longest / MINUTES_STEP).to_integral_value(ROUND_CEILING)
    made = generate(
        Request(
            days_per_week=len(content.days) - 1,
            goal=content.goal,
            equipment=frozenset(review.lifts[e.exercise_id].equipment for e in planned),
            session_minutes=max(MIN_SESSION_MINUTES, int(steps) * MINUTES_STEP),
        ),
        list(review.lifts.values()),
    )
    anywhere = _first_places(planned)
    days = []
    for day, old in zip(made.days, content.days, strict=False):
        carried = {**anywhere, **_first_places(old.exercises)}
        exercises = tuple(_planned(p, carried.get(p.exercise.id)) for p in day.exercises)
        days.append(SnapshotDay(name=day.name, weekday=None, start_time=None, exercises=exercises))
    return content.model_copy(update={"days": tuple(days)})


def _first_places(exercises: Sequence[SnapshotExercise]) -> dict[int, SnapshotExercise]:
    """By exercise, its first place. The generator plans an exercise at most once a day."""
    return {e.exercise_id: e for e in reversed(exercises)}


def _planned(made: PlannedExercise, old: SnapshotExercise | None) -> SnapshotExercise:
    return SnapshotExercise(
        exercise_id=made.exercise.id,
        sets=made.sets,
        rep_min=made.rep_min,
        rep_max=made.rep_max,
        rest_seconds=made.rest_seconds,
        start_weight_kg=None if old is None else old.start_weight_kg,
        progression=Progression.DOUBLE if old is None else old.progression,
    )


def _with_shorter_days(review: Review) -> ProgramSnapshot:
    days = tuple(_shorter(day, review.lifts) for day in review.content.days)
    return review.content.model_copy(update={"days": days})


def _shorter(day: SnapshotDay, lifts: Mapping[int, Lift]) -> SnapshotDay:
    """The day trimmed as the generator trims one to its session length: it drops the last of an
    exercise first, so the k-th that is left is the day's k-th. A day that would lose its only
    exercise stays as it is."""
    planned = _as_generated(day, lifts)
    kept = fit(
        planned.exercises, max(MIN_SESSION_MINUTES, int(planned.minutes) - SHORTER_BY_MINUTES)
    )
    if not kept:
        return day
    sets = dict(zip(places(p.exercise.id for p in kept), (p.sets for p in kept), strict=True))
    old = zip(places(e.exercise_id for e in day.exercises), day.exercises, strict=True)
    exercises = [e.model_copy(update={"sets": sets[place]}) for place, e in old if place in sets]
    return day.model_copy(update={"exercises": tuple(exercises)})


def _as_generated(day: SnapshotDay, lifts: Mapping[int, Lift]) -> Day:
    """The day as the generator sees one. An exercise without a movement pattern is an accessory
    to it: it goes first."""
    return Day(
        day.name,
        tuple(
            PlannedExercise(
                lifts[e.exercise_id],
                lifts[e.exercise_id].role or Role.ACCESSORY,
                e.sets,
                e.rep_min,
                e.rep_max,
                e.rest_seconds,
            )
            for e in day.exercises
        ),
    )
