"""P9.1, ADR 0042: a goal's progress, a least-squares line through its kind's series projected to
its target (`docs/log/P9.1-brief.md`, plan 3.5, answers A7 and A9). Pure.

The slope is `stats/body.py`'s least-squares slope (x = days from the first point); `down` when
the target lies below the start (below the current value without a start). `achieved` when the
current value reached the target; `insufficient_data` without a current value or with fewer than
2 points that hold data, and then no projected number. Floats, unrounded: the answer rounds. The
fixtures are computed by hand below, not by the code under test. Invented values only.
"""

import random
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal

import pytest

from trainsync.modules.body.daily import DailyValue
from trainsync.modules.body.trend import ema
from trainsync.modules.stats.goal_schemas import GoalStatus
from trainsync.modules.stats.goal_series import (
    daily_series,
    trend_series,
    weekly_series,
    weeks_before,
)
from trainsync.modules.stats.projection import Progress, Series, project


def _oct(day: int) -> date:
    return date(2026, 10, day)


# Fixture (a), plan 3.5: a weight goal of 78.00 kg by 2026-12-31, created 2026-10-01 (start: the
# trend on 10-01, 80.00), as of 2026-10-29. The trend of `tests/unit/modules/body/test_trend.py`
# on the days with a weight in 10-02 .. 10-29 (10-01 is the 29th day back, outside):
WEIGHT = Series(
    points=[
        (_oct(2), 80.1),
        (_oct(4), 79.99),
        (_oct(8), 79.981),
        (_oct(9), 80.0329),
        (_oct(29), 79.82961),
    ],
    current=79.82961,
    last_day=_oct(29),
    with_data=5,
)
# x = 0, 2, 6, 7, 27 (days from 10-02); mean x = 42 / 5 = 8.4
# mean y = (80.1 + 79.99 + 79.981 + 80.0329 + 79.82961) / 5 = 399.93351 / 5 = 79.986702
# Sxx = 8.4^2 + 6.4^2 + 2.4^2 + 1.4^2 + 18.6^2 = 70.56 + 40.96 + 5.76 + 1.96 + 345.96 = 465.2
# Sxy = sum (x - mean x) y = -8.4 x 80.1 - 6.4 x 79.99 - 2.4 x 79.981 - 1.4 x 80.0329
#       + 18.6 x 79.82961 = -3.945714
# slope = -3.945714 / 465.2 = -0.0084817584 kg a day; rate = x 7 = -0.0593723 kg a week
# projected value on 12-31 (63 days after 10-29) = 79.82961 - 0.0084817584 x 63 = 79.2952592
# days to the target = (78 - 79.82961) / -0.0084817584 = 215.71 -> ceil 216: 2027-06-02
# progress = (80.00 - 79.82961) / (80.00 - 78.00) x 100 = 8.5195 %


def test_a_weight_goal_answers_fixture_a() -> None:
    progress = project(WEIGHT, start=80.0, target=78.0, target_date=date(2026, 12, 31))
    assert progress.status is GoalStatus.OK
    assert progress.rate_per_week == pytest.approx(-0.0593723, abs=1e-7)
    assert progress.projected_value == pytest.approx(79.2952592, abs=1e-7)
    assert progress.projected_date == date(2027, 6, 2)  # floor would give 06-01
    assert progress.on_track is False  # 79.30 is above 78
    assert progress.progress_pct == pytest.approx(8.5195, abs=1e-7)


# Fixture (b), plan 3.5: a running goal of 30 km a week by 2026-12-28, created on Tuesday
# 2026-09-15 (start: the week before its week, 09-07, 12 km), as of Thursday 2026-10-29: the 8
# complete weeks before the week of 10-26, a week without a run counting 0.
MONDAYS = [date(2026, 8, 31) + timedelta(weeks=i) for i in range(8)]
KM = [10.0, 12.0, 0.0, 14.0, 15.0, 16.0, 18.0, 20.0]
RUNNING = Series(
    points=list(zip(MONDAYS, KM, strict=True)), current=20.0, last_day=_oct(19), with_data=7
)
# x = 0, 7, ..., 49; mean x = 24.5; mean y = 105 / 8 = 13.125
# Sxx = 2 x (24.5^2 + 17.5^2 + 10.5^2 + 3.5^2) = 2 x 1029 = 2058
# Sxy = -24.5 x 10 - 17.5 x 12 - 10.5 x 0 - 3.5 x 14 + 3.5 x 15 + 10.5 x 16 + 17.5 x 18
#       + 24.5 x 20 = -245 - 210 - 0 - 49 + 52.5 + 168 + 315 + 490 = 521.5
# slope = 521.5 / 2058 = 0.2534014 km a day; rate = 1.7738095 km a week
# projected value on 12-28 (70 days after the last week's Monday, 10-19) = 20 + 0.2534014 x 70
#   = 37.7380952
# days to the target = (30 - 20) / 0.2534014 = 39.46 -> 40: 10-19 + 40 = 2026-11-28
# progress = (12 - 20) / (12 - 30) x 100 = 44.444 %


def test_a_running_goal_answers_fixture_b() -> None:
    progress = project(RUNNING, start=12.0, target=30.0, target_date=date(2026, 12, 28))
    assert progress.status is GoalStatus.OK
    assert progress.rate_per_week == pytest.approx(1.7738095, abs=1e-7)
    assert progress.projected_value == pytest.approx(37.7380952, abs=1e-7)
    assert progress.projected_date == date(2026, 11, 28)
    assert progress.on_track is True
    assert progress.progress_pct == pytest.approx(44.4444444, abs=1e-7)


def test_without_a_current_value_there_is_no_progress() -> None:
    empty = Series(points=[], current=None, last_day=None, with_data=0)
    assert project(empty, start=None, target=78.0, target_date=date(2026, 12, 31)) == Progress(
        status=GoalStatus.INSUFFICIENT_DATA,
        progress_pct=None,
        rate_per_week=None,
        projected_value=None,
        projected_date=None,
        on_track=None,
    )


def test_one_point_is_too_little_data_for_a_line() -> None:
    one = Series(points=[(_oct(29), 79.5)], current=79.5, last_day=_oct(29), with_data=1)
    progress = project(one, start=80.0, target=78.0, target_date=date(2026, 12, 31))
    # No line, so nothing projected; the start and the current value still give the progress:
    # (80.0 - 79.5) / (80.0 - 78.0) x 100 = 25 %.
    assert progress == Progress(
        status=GoalStatus.INSUFFICIENT_DATA,
        progress_pct=pytest.approx(25.0),
        rate_per_week=None,
        projected_value=None,
        projected_date=None,
        on_track=None,
    )


def test_one_week_with_data_is_too_little_data_although_eight_weeks_give_a_line() -> None:
    # Seven weeks without a run count 0 and hold no data: a line through them says nothing.
    weeks = Series(
        points=[(monday, 20.0 if monday == _oct(19) else 0.0) for monday in MONDAYS],
        current=20.0,
        last_day=_oct(19),
        with_data=1,
    )
    progress = project(weeks, start=0.0, target=30.0, target_date=date(2026, 12, 28))
    assert progress.status is GoalStatus.INSUFFICIENT_DATA
    assert (progress.rate_per_week, progress.projected_value) == (None, None)
    assert (progress.projected_date, progress.on_track) == (None, None)
    assert progress.progress_pct == pytest.approx(200 / 3)  # (0 - 20) / (0 - 30) x 100


def test_a_target_reached_is_achieved_with_no_date_to_reach_it() -> None:
    # Down: 79.82961 is not yet 79.9; once the target is 79.9 the trend is below it.
    progress = project(WEIGHT, start=80.0, target=79.9, target_date=date(2026, 12, 31))
    assert progress.status is GoalStatus.ACHIEVED
    assert progress.projected_date is None
    assert progress.on_track is True
    # The line is still drawn: rate and value as in fixture (a).
    assert progress.rate_per_week == pytest.approx(-0.0593723, abs=1e-7)
    assert progress.projected_value == pytest.approx(79.2952592, abs=1e-7)
    # (80.0 - 79.82961) / (80.0 - 79.9) x 100 = 170.39 %: not clamped.
    assert progress.progress_pct == pytest.approx(170.39, abs=1e-6)

    # Up: 20 km reached a target of 20 km (reached means on or past it).
    up = project(RUNNING, start=12.0, target=20.0, target_date=None)
    assert (up.status, up.projected_date, up.on_track) == (GoalStatus.ACHIEVED, None, None)


def test_achieved_comes_before_too_little_data_and_before_the_line() -> None:
    # One weigh-in past the target: achieved, though one point draws no line.
    one = Series(points=[(_oct(29), 77.0)], current=77.0, last_day=_oct(29), with_data=1)
    progress = project(one, start=80.0, target=78.0, target_date=date(2026, 12, 31))
    assert (progress.status, progress.on_track) == (GoalStatus.ACHIEVED, True)
    assert (progress.rate_per_week, progress.projected_value, progress.projected_date) == (
        None,
        None,
        None,
    )
    # Up from 79.0 to 79.5: 79.82961 reached it, while the falling line is at 79.30 on 12-31.
    back = project(WEIGHT, start=79.0, target=79.5, target_date=date(2026, 12, 31))
    assert (back.status, back.on_track, back.projected_date) == (GoalStatus.ACHIEVED, True, None)
    assert back.projected_value == pytest.approx(79.2952592, abs=1e-7)


def test_a_line_pointing_away_from_the_target_has_no_date() -> None:
    # The same running weeks for a goal below them (start 25 km, target 15 km): the line rises.
    progress = project(RUNNING, start=25.0, target=15.0, target_date=date(2026, 12, 28))
    assert progress.status is GoalStatus.OK
    assert progress.projected_date is None
    assert progress.on_track is False  # 37.74 km is not down at 15 km
    assert progress.projected_value == pytest.approx(37.7380952, abs=1e-7)
    # (25 - 20) / (25 - 15) x 100 = 50 %
    assert progress.progress_pct == pytest.approx(50.0)

    # Fixture (a)'s falling trend for a weight goal above it (start 79, target 82).
    away = project(WEIGHT, start=79.0, target=82.0, target_date=date(2026, 12, 31))
    assert (away.status, away.projected_date, away.on_track) == (GoalStatus.OK, None, False)


def test_without_a_target_date_there_is_no_value_at_it_and_no_judgement() -> None:
    progress = project(WEIGHT, start=80.0, target=78.0, target_date=None)
    assert (progress.projected_value, progress.on_track) == (None, None)
    assert progress.projected_date == date(2027, 6, 2)  # the line still reaches the target


def test_without_a_start_the_current_value_decides_the_direction() -> None:
    # 78 < 79.82961: down, as in fixture (a); no start, so no progress.
    progress = project(WEIGHT, start=None, target=78.0, target_date=date(2026, 12, 31))
    assert (progress.status, progress.projected_date) == (GoalStatus.OK, date(2027, 6, 2))
    assert progress.progress_pct is None


def test_a_start_equal_to_the_target_gives_no_progress() -> None:
    progress = project(RUNNING, start=30.0, target=30.0, target_date=None)
    assert progress.progress_pct is None
    # Not down (30 is not below 30): up, and 20 km has not reached 30 km.
    assert (progress.status, progress.projected_date) == (GoalStatus.OK, date(2026, 11, 28))


# ---------------------------------------------------------------- a value that does not move (P9.9)

AS_OF = _oct(29)


def _the_same_lift(rng: random.Random) -> Series:
    """The same best e1RM on 2 to 12 of the last 28 days."""
    best = Decimal(rng.randint(2000, 25000)) / 100
    ago = rng.sample(range(28), rng.randint(2, 12))
    return daily_series({AS_OF - timedelta(days=n): best for n in ago}, AS_OF)


def _the_same_weight(rng: random.Random) -> Series:
    """The same weight on most of the last 150 days."""
    weight = Decimal(rng.randint(5000, 12000)) / 100
    days = [n for n in range(149, -1, -1) if rng.random() < 0.8]
    return trend_series(ema(DailyValue(AS_OF - timedelta(days=n), weight) for n in days), AS_OF)


def _the_same_weight_after_another(rng: random.Random) -> Series:
    """The same weight on each of the last 150 days and 4 kg more or less on the day before them,
    from which the trend never quite gets away."""
    weight = Decimal(rng.randint(5000, 12000)) / 100
    days = [DailyValue(AS_OF - timedelta(days=150), weight + rng.choice([-4, 4]))]
    days += [DailyValue(AS_OF - timedelta(days=n), weight) for n in range(149, -1, -1)]
    return trend_series(ema(days), AS_OF)


def _level_weeks(rng: random.Random, scale: float) -> Series:
    """8 weeks that go up and down around a line that is level: a week gets twice what each of its
    two neighbours gives up, which leaves the slope alone."""
    tenths = [rng.randint(50_000, 600_000)] * 8
    for week in range(1, 7):
        more = rng.randint(-900, 900)
        tenths[week] += 2 * more
        tenths[week - 1] -= more
        tenths[week + 1] -= more
    monday = weeks_before(AS_OF).start
    totals = {monday + timedelta(weeks=week): n / 10 for week, n in enumerate(tenths)}
    return weekly_series(totals, AS_OF, scale)


@pytest.mark.parametrize(
    "made_up",
    [
        pytest.param(_the_same_lift, id="a lift"),
        pytest.param(_the_same_weight, id="a weight, for 150 days"),
        pytest.param(_the_same_weight_after_another, id="a weight, for 150 days after another one"),
        pytest.param(lambda rng: _level_weeks(rng, 1), id="the volume of a week"),
        pytest.param(lambda rng: _level_weeks(rng, 1000), id="the running of a week"),
    ],
)
def test_a_value_that_does_not_move_gets_an_answer_without_a_date(
    made_up: Callable[[random.Random], Series],
) -> None:
    """Rounding leaves some of these lines a slope that is not quite 0, and the day on which such a
    line reaches a goal is past the calendar: `date` cannot name it."""
    rng = random.Random(9)
    not_quite_flat = 0
    for _ in range(2000):
        series = made_up(rng)
        current = series.current
        assert current is not None
        for target in (current * 0.9, current * 1.1):
            progress = project(series, None, target, date(2026, 12, 31))
            assert (progress.status, progress.projected_date) == (GoalStatus.OK, None)
            assert progress.projected_value == pytest.approx(current, abs=0.005)
            assert progress.on_track is False
            not_quite_flat += progress.rate_per_week != 0
    assert not_quite_flat > 0, "every line was flat to the last digit: these series prove nothing"


# A change of 2^-20 a day, about 1 g: a line that rises or falls by it needs as many days to a
# target as there are 2^-20 between them. All of these numbers are exact as floats.
SLOPE = 2.0**-20
DAYS_LEFT = (date.max - AS_OF).days


@pytest.mark.parametrize("sign", [1, -1], ids=["up", "down"])
@pytest.mark.parametrize(
    ("days", "reached"),
    [
        (DAYS_LEFT - 1, date.max - timedelta(days=1)),
        (DAYS_LEFT - 0.5, date.max),
        (DAYS_LEFT, date.max),
        (DAYS_LEFT + 0.5, None),
        (DAYS_LEFT + 1, None),
    ],
    ids=["the day before the last", "within the last", "the last", "after it", "a day after it"],
)
def test_a_small_slope_has_a_date_up_to_the_last_day_of_the_calendar(
    sign: int, days: float, reached: date | None
) -> None:
    start, current = 64.0, 64.0 + sign * 8 * SLOPE
    points = [(AS_OF - timedelta(days=8), start), (AS_OF, current)]
    series = Series(points, current, AS_OF, with_data=2)
    progress = project(series, start, current + sign * days * SLOPE, target_date=None)
    assert progress.rate_per_week == sign * 7 * SLOPE
    assert (progress.status, progress.projected_date) == (GoalStatus.OK, reached)
