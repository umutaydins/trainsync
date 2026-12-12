"""P9.1, ADR 0042: the trend weight, an exponential moving average with alpha 0.1 over the daily
weights, and its 7- and 28-day changes (`docs/log/P9.1-brief.md`, plan 3.3, answer A7).

One step per day that has a weight, seeded at the first one; a day without a weight adds no point
and keeps the trend (carried forward). `Decimal`, unrounded: the answer rounds, not this code.
The fixture is computed by hand below, not by the code under test. Invented weights only.
"""

from datetime import date
from decimal import Decimal

from trainsync.modules.body.daily import DailyValue
from trainsync.modules.body.trend import ALPHA, TrendPoint, change, ema, trend_on


def _oct(day: int) -> date:
    return date(2026, 10, day)


DAYS = [
    DailyValue(_oct(1), Decimal("80.00")),
    DailyValue(_oct(2), Decimal("81.00")),
    DailyValue(_oct(4), Decimal("79.00")),
    DailyValue(_oct(8), Decimal("79.90")),
    DailyValue(_oct(9), Decimal("80.50")),
    DailyValue(_oct(29), Decimal("78.00")),
]
# T(10-01) = w                                           = 80.00
# T(10-02) = 80.00     + 0.1 x (81.00 - 80.00)     = 80.00 + 0.100    = 80.100
# T(10-04) = 80.100    + 0.1 x (79.00 - 80.100)    = 80.100 - 0.1100  = 79.9900
# T(10-08) = 79.9900   + 0.1 x (79.90 - 79.9900)   = 79.9900 - 0.00900 = 79.98100
# T(10-09) = 79.98100  + 0.1 x (80.50 - 79.98100)  = 79.98100 + 0.051900 = 80.032900
# T(10-29) = 80.032900 + 0.1 x (78.00 - 80.032900) = 80.032900 - 0.2032900 = 79.8296100
# No point on 10-03, 10-05 to 10-07, 10-10 to 10-28.
TRENDS = [
    TrendPoint(_oct(1), Decimal("80.00"), Decimal("80.00")),
    TrendPoint(_oct(2), Decimal("81.00"), Decimal("80.100")),
    TrendPoint(_oct(4), Decimal("79.00"), Decimal("79.9900")),
    TrendPoint(_oct(8), Decimal("79.90"), Decimal("79.98100")),
    TrendPoint(_oct(9), Decimal("80.50"), Decimal("80.032900")),
    TrendPoint(_oct(29), Decimal("78.00"), Decimal("79.8296100")),
]


def test_alpha_is_a_tenth() -> None:
    assert Decimal("0.1") == ALPHA


def test_one_step_per_day_with_a_weight_and_no_point_for_a_gap() -> None:
    points = ema(DAYS)
    assert points == TRENDS
    # Exact, not rounded: 79.8296100 is kept to its last digit.
    assert points[-1].trend == Decimal("79.82961")


def test_a_gap_keeps_the_trend_of_the_last_day_with_a_weight() -> None:
    assert trend_on(TRENDS, date(2026, 9, 30)) is None  # before the first weight
    assert trend_on(TRENDS, _oct(1)) == Decimal("80.00")
    assert trend_on(TRENDS, _oct(3)) == Decimal("80.100")  # carried from 10-02
    assert trend_on(TRENDS, _oct(7)) == Decimal("79.9900")  # carried from 10-04
    assert trend_on(TRENDS, _oct(28)) == Decimal("80.032900")  # carried from 10-09
    assert trend_on(TRENDS, date(2026, 12, 1)) == Decimal("79.8296100")


def test_the_changes_at_the_end_of_the_range() -> None:
    # as_of 10-29: 7 days back is 10-22, carried from 10-09; 28 days back is 10-01.
    #   7-day:  79.8296100 - 80.032900 = -0.2032900
    #   28-day: 79.8296100 - 80.00     = -0.1703900
    assert change(TRENDS, _oct(29), 7) == Decimal("-0.2032900")
    assert change(TRENDS, _oct(29), 28) == Decimal("-0.1703900")
    # as_of 10-12, a day without a weight: T(10-12) is carried from 10-09, T(10-05) from 10-04.
    #   7-day:  80.032900 - 79.9900 = 0.042900 (anchored at the last weigh-in, 10-09, it would
    #           be 80.032900 - 80.100 = -0.067100: this case tells the two apart)
    #   28-day: nothing on or before 09-14: None
    assert change(TRENDS, _oct(12), 7) == Decimal("0.042900")
    assert change(TRENDS, _oct(12), 28) is None
    # as_of 10-10: T(10-10) carried from 10-09, T(10-03) from 10-02: 80.032900 - 80.100.
    assert change(TRENDS, _oct(10), 7) == Decimal("-0.067100")
    assert change(TRENDS, _oct(10), 28) is None


def test_one_weight_and_none() -> None:
    one = ema([DailyValue(_oct(18), Decimal("77.70"))])
    assert one == [TrendPoint(_oct(18), Decimal("77.70"), Decimal("77.70"))]
    assert change(one, _oct(18), 7) is None  # nothing on or before 10-11
    assert change(one, _oct(25), 7) == Decimal("0")  # 77.70 carried to both ends
    assert ema([]) == []
    assert trend_on([], _oct(18)) is None
    assert change([], _oct(18), 7) is None
