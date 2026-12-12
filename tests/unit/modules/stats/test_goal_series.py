"""P9.1, ADR 0042: the windows of a goal's series (`docs/log/P9.1-brief.md`, plan 3.5). Pure.

A day kind takes the 28 days ending on the day asked for (that day and the 27 before it); a weekly
kind takes the 8 complete ISO weeks before that day's week (the week it is in is left out), and a
week without data counts 0 but holds no data. Invented values only.
"""

from datetime import date, timedelta
from decimal import Decimal

from trainsync.modules.body.trend import TrendPoint
from trainsync.modules.stats.goal_series import (
    daily_series,
    trend_series,
    weekly_series,
    weeks_before,
)
from trainsync.modules.stats.periods import Window
from trainsync.modules.stats.projection import Series


def _oct(day: int) -> date:
    return date(2026, 10, day)


TRENDS = [
    TrendPoint(_oct(1), Decimal("80.00"), Decimal("80.00")),
    TrendPoint(_oct(2), Decimal("81.00"), Decimal("80.100")),
    TrendPoint(_oct(29), Decimal("78.00"), Decimal("79.8296100")),
]


def test_a_trend_kind_takes_the_trend_of_the_28_days_ending_on_the_day() -> None:
    # 10-02 is 27 days before 10-29 (in), 10-01 is 28 days before (out).
    assert trend_series(TRENDS, _oct(29)) == Series(
        points=[(_oct(2), 80.1), (_oct(29), 79.82961)],
        current=79.82961,
        last_day=_oct(29),
        with_data=2,
    )


def test_a_trend_kind_carries_the_trend_forward_past_its_window() -> None:
    # 10-28: 10-01 .. 10-28, 10-29 is after the day; the trend of 10-02 is carried to 10-28.
    assert trend_series(TRENDS, _oct(28)) == Series(
        points=[(_oct(1), 80.0), (_oct(2), 80.1)], current=80.1, last_day=_oct(2), with_data=2
    )
    # 11-26: no point in 10-30 .. 11-26, the last trend still current.
    later = trend_series(TRENDS, date(2026, 11, 26))
    assert (later.points, later.current, later.last_day) == ([], 79.82961, _oct(29))
    # Before the first value: nothing.
    assert trend_series(TRENDS, date(2026, 9, 30)) == Series([], None, None, 0)


BEST = {
    _oct(1): Decimal("116.67"),
    _oct(2): Decimal("112.75"),
    _oct(29): Decimal("124.67"),
    _oct(30): Decimal("130.00"),
}


def test_a_daily_kind_takes_the_28_days_ending_on_the_day_and_its_last_point() -> None:
    assert daily_series(BEST, _oct(29)) == Series(
        points=[(_oct(2), 112.75), (_oct(29), 124.67)],
        current=124.67,
        last_day=_oct(29),
        with_data=2,
    )
    # 10-31: 10-04 .. 10-31 holds 10-29 and 10-30 only.
    assert daily_series(BEST, _oct(31)).points == [(_oct(29), 124.67), (_oct(30), 130.0)]
    # Nothing in the 28 days: no current value (an e1RM is not carried forward).
    assert daily_series(BEST, date(2026, 11, 27)) == Series([], None, None, 0)


def test_the_weeks_before_a_day_are_the_8_complete_weeks_before_its_week() -> None:
    # Thursday 10-29 and Monday 10-26 are in the week of 10-26: Mondays 08-31 .. 10-19.
    assert weeks_before(_oct(29)) == Window(date(2026, 8, 31), _oct(25))
    assert weeks_before(_oct(26)) == Window(date(2026, 8, 31), _oct(25))
    # Sunday 10-25 is in the week of 10-19: Mondays 08-24 .. 10-12.
    assert weeks_before(_oct(25)) == Window(date(2026, 8, 24), _oct(18))


def test_a_weekly_kind_sums_each_week_and_counts_an_empty_one_as_0() -> None:
    totals = {
        date(2026, 8, 30): 9000.0,  # Sunday of the week of 08-24: before the window
        date(2026, 8, 31): 4000.0,  # the first Monday
        date(2026, 9, 16): 2500.0,
        date(2026, 9, 20): 2000.0,  # Sunday of the week of 09-14
        _oct(25): 6500.0,  # the last Sunday of the window
        _oct(26): 9999.0,  # the week of 10-29 itself: left out
    }
    mondays = [date(2026, 8, 31) + timedelta(weeks=i) for i in range(8)]
    values = [4000.0, 0.0, 4500.0, 0.0, 0.0, 0.0, 0.0, 6500.0]
    assert weekly_series(totals, _oct(29)) == Series(
        points=list(zip(mondays, values, strict=True)),
        current=6500.0,
        last_day=_oct(19),
        with_data=3,
    )
    # Metres to kilometres; a week of 0 still counts as a point.
    km = weekly_series({_oct(20): 12000.0}, _oct(29), scale=1000)
    assert (km.points[-1], km.current, km.with_data) == ((_oct(19), 12.0), 12.0, 1)
    assert [v for _, v in km.points[:-1]] == [0.0] * 7
