"""P9.6, ADR 0046 (row A of docs/log/P9.6-brief.md): the expenditure estimated from the food log and
the daily weights. Pure, hand-computed.

The person: male, born 1991, 180 cm, 80 kg, so a BMR of 10 x 80 + 6.25 x 180 - 5 x 35 + 5 = 1755.
A day counts as logged from 0.8 x 1755 = 1404 kcal on, and an estimate lies between 1.2 x 1755 =
2106 and 2.5 x 1755 = 4387.5.

Days are numbered: day 1 is the first of the latest 21 days and day 21 the last (`AS_OF`), so the
windows end on the days 21, 14, 7 and 0, and day -20 is the first that any of them reads.
"""

from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from decimal import Decimal

import pytest

from trainsync.modules.body.daily import DailyValue
from trainsync.modules.nutrition.expenditure import (
    TdeeGap,
    Window,
    estimate,
    logged_day_kcal,
)
from trainsync.modules.nutrition.schemas import TdeeWindowOut

D = Decimal
AS_OF = date(2026, 12, 12)
BMR = D("1755.0")
DAYS = range(1, 22)  # the latest 21
ALL_DAYS = range(-20, 22)  # every day that is read
NO_LOGS, NO_WEIGHTS = TdeeGap.NOT_ENOUGH_LOGGED_DAYS, TdeeGap.NOT_ENOUGH_WEIGHTS


def day(number: int) -> date:
    return AS_OF + timedelta(days=number - 21)


def eaten(kcal: str, days: Iterable[int] = DAYS) -> dict[date, Decimal]:
    return {day(n): D(kcal) for n in days}


def weighed(kg: Mapping[int, Decimal]) -> list[DailyValue]:
    return [DailyValue(day(n), value) for n, value in sorted(kg.items())]


def steady(days: Iterable[int] = ALL_DAYS) -> list[DailyValue]:
    """The same weight on each of the days: a slope of 0, so the estimate is the mean intake."""
    return weighed(dict.fromkeys(days, D("80.00")))


def latest(
    log: Mapping[date, Decimal], weights: list[DailyValue] | None = None, bmr: Decimal = BMR
) -> Window:
    return estimate(log, steady() if weights is None else weights, bmr, AS_OF).windows[0]


@pytest.mark.parametrize(
    ("kcal", "per_day", "expected"),
    [
        # 0.05 kg less a day is 0.05 x 7700 = 385 kcal a day more than was eaten: 2000 + 385
        ("2000", "-0.05", "2385.0"),
        ("2800", "0.05", "2415.0"),  # 0.05 kg more a day: 2800 - 385
    ],
    ids=["a loss", "a gain"],
)
def test_one_window_is_the_intake_minus_the_slope_of_the_weight(
    kcal: str, per_day: str, expected: str
) -> None:
    weights = weighed({n: D("82.00") + (n - 1) * D(per_day) for n in DAYS})
    got = estimate(eaten(kcal), weights, BMR, AS_OF)
    assert got.windows[0] == Window(
        first_day=date(2026, 11, 22),
        last_day=AS_OF,
        logged_days=21,
        partly_logged_days=0,
        weights=21,
        mean_intake=D(kcal),
        kg_per_day=D(per_day),
    )
    assert (got.windows[0].days, got.windows[0].tdee) == (21, D(expected))
    # The window a week before holds the log's first 14 days and gives the same.
    assert (got.windows[1].days, got.windows[1].tdee) == (14, D(expected))
    assert (got.tdee, got.gap) == (D(expected), None)


def test_one_mistyped_weight_changes_nothing() -> None:
    # 73.00 for the 82.00 of day 1 moves 20 of the 210 slopes; the other 190 are all -0.05.
    weights = weighed({n: D("82.00") - (n - 1) * D("0.05") for n in DAYS} | {1: D("73.00")})
    assert estimate(eaten("2000"), weights, BMR, AS_OF).tdee == D("2385.0")


# Six weeks whose windows of three weeks mean 2700, 2400, 2550 and 2400, the oldest first:
# (3000 + 2400 + 2700) / 3, (2400 + 2700 + 2100) / 3, (2700 + 2100 + 2850) / 3 and
# (2100 + 2850 + 2250) / 3.
WEEKS = ("3000", "2400", "2700", "2100", "2850", "2250")
SIX_WEEKS = {day(n): D(WEEKS[(n + 20) // 7]) for n in ALL_DAYS}


def test_the_windows_are_smoothed_from_the_oldest_on() -> None:
    # (2 x 2700 + 2400) / 3 = 2600; (2 x 2600 + 2550) / 3 = 2583.33;
    # (2 x 2583.33 + 2400) / 3 = 2522.22
    got = estimate(SIX_WEEKS, steady(), BMR, AS_OF)
    assert [w.tdee for w in got.windows] == [D(2400), D(2550), D(2400), D(2700)]
    assert [(w.first_day, w.last_day) for w in got.windows] == [
        (date(2026, 11, 22), date(2026, 12, 12)),
        (date(2026, 11, 15), date(2026, 12, 5)),
        (date(2026, 11, 8), date(2026, 11, 28)),
        (date(2026, 11, 1), date(2026, 11, 21)),
    ]
    assert (got.tdee, got.gap) == (D("2522.2"), None)


def test_a_window_without_an_estimate_is_passed_over() -> None:
    # Weights on 13 days, so that only the window of the days -13 to 7 has fewer than six:
    # -20 to 0 has seven over 16 days, -13 to 7 two, -6 to 14 six over 17, 1 to 21 six over 12.
    weights = steady([-20, -19, -18, -17, -16, -8, -4, 9, 10, 11, 12, 13, 21])
    got = estimate(SIX_WEEKS, weights, BMR, AS_OF)
    assert [w.tdee for w in got.windows] == [D(2400), D(2550), None, D(2700)]
    assert (got.windows[2].weights, got.windows[2].gap) == (2, NO_WEIGHTS)
    # (2 x 2700 + 2550) / 3 = 2650; (2 x 2650 + 2400) / 3 = 2566.67
    assert got.tdee == D("2566.7")


def test_without_the_latest_window_there_is_no_estimate() -> None:
    # Nothing logged in the last week: 14 of the 21 days.
    log = {d: kcal for d, kcal in SIX_WEEKS.items() if d <= day(14)}
    got = estimate(log, steady(), BMR, AS_OF)
    assert [w.tdee for w in got.windows] == [None, D(2550), D(2400), D(2700)]
    assert (got.tdee, got.gap) == (None, NO_LOGS)


def test_nothing_logged_gives_no_estimate() -> None:
    got = estimate({}, [], BMR, AS_OF)
    assert (got.tdee, got.gap) == (None, NO_LOGS)
    assert got.windows == tuple(
        Window(last - timedelta(days=20), last, 0, 0, 0, gap=NO_LOGS)
        for last in (day(21), day(14), day(7), day(0))
    )


def test_a_partly_logged_day_is_counted_and_left_out_of_the_mean() -> None:
    # 17 days of 2200 and four breakfasts of 700; with them the mean would be
    # (17 x 2200 + 4 x 700) / 21 = 1914.3
    got = latest(eaten("2200") | eaten("700", [5, 9, 13, 17]))
    assert (got.days, got.logged_days, got.partly_logged_days) == (21, 17, 4)
    assert (got.mean_intake, got.tdee) == (D(2200), D(2200))


@pytest.mark.parametrize(
    ("kcal", "logged", "partly", "gap"),
    [("1404.0", 17, 0, None), ("1403.9", 16, 1, NO_LOGS)],
)
def test_a_day_counts_as_logged_from_80_percent_of_the_bmr_on(
    kcal: str, logged: int, partly: int, gap: TdeeGap | None
) -> None:
    # 16 other days logged and 4, 8, 12 and 16 not: day 20 decides whether 17 of 21 are.
    log = eaten("2200", set(DAYS) - {4, 8, 12, 16}) | eaten(kcal, [20])
    got = latest(log)
    assert (got.days, got.logged_days, got.partly_logged_days, got.gap) == (
        21,
        logged,
        partly,
        gap,
    )


def test_the_number_that_decides_a_logged_day_is_the_one_shown() -> None:
    # 0.8 x 1596.3 = 1277.04, shown as 1277.0
    bmr = D("1596.3")
    assert logged_day_kcal(bmr) == D("1277.0")
    assert latest(eaten("1277.0"), bmr=bmr).logged_days == 21


@pytest.mark.parametrize(
    ("first", "missing", "days", "logged", "gap"),
    [
        (1, {4, 8, 12, 16}, 21, 17, None),  # 81 %
        # 16 of 21 are 76 %, and no shorter window that begins with a logged day has 80 %:
        # 15 of 20, 14 of 19, 13 of 17, 12 of 16, 11 of 15
        (1, {4, 8, 12, 16, 20}, 21, 16, NO_LOGS),
        (2, {5, 9, 13, 17}, 20, 16, None),  # exactly 80 % of 20
        (8, set(), 14, 14, None),  # a log that is 14 days old
        (8, {10, 15}, 14, 12, None),  # 86 % of 14
        (8, {10, 13, 16}, 21, 11, NO_LOGS),  # 79 % of 14
        (9, set(), 21, 13, NO_LOGS),  # 13 days old, every one logged
    ],
    ids=["17 of 21", "16 of 21", "16 of 20", "14 of 14", "12 of 14", "11 of 14", "13 days"],
)
def test_the_window_is_the_longest_that_begins_with_a_logged_day_and_has_80_percent(
    first: int, missing: set[int], days: int, logged: int, gap: TdeeGap | None
) -> None:
    got = latest(eaten("2200", set(range(first, 22)) - missing))
    assert (got.days, got.logged_days, got.gap) == (days, logged, gap)
    assert got.first_day == day(22 - days)
    assert (got.tdee is None) == (gap is not None)


@pytest.mark.parametrize(
    ("on", "gap"),
    [
        ([1, 2, 3, 4, 5, 13], None),  # six, twelve days from the first to the last
        ([1, 2, 3, 4, 13], NO_WEIGHTS),  # five
        ([1, 2, 3, 4, 5, 12], NO_WEIGHTS),  # eleven days
    ],
    ids=["six over twelve days", "five", "six over eleven days"],
)
def test_a_window_needs_six_weights_over_twelve_days(on: list[int], gap: TdeeGap | None) -> None:
    # The weights of the days before the window do not count for it.
    got = latest(eaten("2200"), steady([*range(-20, 1), *on]))
    assert (got.days, got.logged_days, got.weights, got.gap) == (21, 21, len(on), gap)
    assert (got.mean_intake is None, got.kg_per_day is None) == (gap is not None, gap is not None)


def test_a_window_that_lacks_only_weights_is_shown_at_its_longest_logged_length() -> None:
    """B3 of the brief: day 1 is not logged, so the window has 20 days, and those hold five of the
    six weights. With 21 days it would show 20 logged days and six weights: enough of both."""
    log = eaten("2200", range(2, 22))
    weights = steady([1, 3, 5, 7, 9, 14])
    got = estimate(log, weights, BMR, AS_OF)
    assert got.windows[0] == Window(day(2), day(21), 20, 0, 5, gap=NO_WEIGHTS)
    assert got.windows[0].days == 20
    assert (got.tdee, got.gap) == (None, NO_WEIGHTS)


@pytest.mark.parametrize(
    ("kcal", "gap"),
    [
        ("2106.0", None),  # 1.2 x 1755
        ("2105.9", TdeeGap.OUT_OF_RANGE),
        ("4387.5", None),  # 2.5 x 1755
        ("4387.6", TdeeGap.OUT_OF_RANGE),
    ],
)
def test_an_estimate_lies_between_1_2_and_2_5_times_the_bmr(kcal: str, gap: TdeeGap | None) -> None:
    got = estimate(eaten(kcal), steady(), BMR, AS_OF)
    assert (got.tdee, got.gap) == (D(kcal) if gap is None else None, gap)
    assert got.windows[0].tdee == D(kcal)  # a window keeps its numbers


def test_the_range_is_judged_on_the_number_shown() -> None:
    # The days 12 to 21 at 2105.9: the latest window means 2106 - 10 x 0.1 / 21 = 2105.952 and the
    # one before it 2106 - 3 x 0.1 / 14 = 2105.979; (2 x 2105.979 + 2105.952) / 3 = 2105.97
    got = estimate(eaten("2106.0") | eaten("2105.9", range(12, 22)), steady(), BMR, AS_OF)
    assert (got.tdee, got.gap) == (D("2106.0"), None)


def test_a_bmr_estimated_ten_percent_too_high_still_gives_an_estimate() -> None:
    """Item 6 of docs/research/energy-expenditure-range.md: the least active who live freely burn
    1.38 times their BMR. With a true BMR of 1755 / 1.1 = 1595.5 that is 2201.7 kcal, 1.25 times
    the estimated one: a lower bound of 1.27 or 1.35 would refuse a correct estimate."""
    got = estimate(eaten("2201.7"), steady(), BMR, AS_OF)
    assert (got.tdee, got.gap) == (D("2201.7"), None)


def test_a_loss_that_began_with_the_window_is_not_underestimated() -> None:
    """Burns 2600 and eats 550 less from day 1 on: 550 / 7700 = 1/14 kg a day. The trend weight,
    which follows slowly, would give 233 kcal too little (S2 of the brief)."""
    before = {n: D("82.00") for n in range(-40, 1)}
    since = {n: D("82.00") - D(n - 1) / 14 for n in DAYS}
    got = estimate(eaten("2050"), weighed(before | since), BMR, AS_OF)
    assert got.tdee == D("2600.0")


def test_the_answer_rounds_a_window_and_never_says_minus_zero() -> None:
    window = Window(day(1), day(21), 17, 4, 10, mean_intake=D("2290.04"), kg_per_day=D("-0.0005"))
    got = TdeeWindowOut.from_window(window)
    # 2290.04 + 0.0005 x 7700 = 2293.89; 7 x -0.0005 = -0.0035 kg a week
    assert got.model_dump(mode="json") == {
        "first_day": "2026-11-22",
        "last_day": "2026-12-12",
        "days": 21,
        "logged_days": 17,
        "partly_logged_days": 4,
        "weights": 10,
        "mean_intake_kcal": 2290.0,
        "weight_change_kg_per_week": 0.0,
        "tdee_kcal": 2293.9,
        "gap": None,
    }
    assert str(got.weight_change_kg_per_week) == "0.0"
