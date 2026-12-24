"""P6.3: double progression on fixtures (hit, miss once, miss twice → deload)."""

from decimal import Decimal

from trainsync.modules.training.math import SetEntry
from trainsync.modules.training.progression import (
    Action,
    Rules,
    Suggestion,
    deload_weight,
    suggest,
)

D = Decimal


def session(weight: str, *reps: int, warmup: bool = False) -> list[SetEntry]:
    return [SetEntry("s", 1, r, D(weight), is_warmup=warmup) for r in reps]


def test_no_history_starts_at_the_planned_weight() -> None:
    assert suggest([], 8, 12, start_weight_kg=D(60)) == Suggestion(Action.START, D(60), None)
    assert suggest([], 8, 12) == Suggestion(Action.START, None, None)
    # Warm-ups alone are no history.
    assert suggest([session("40", 10, warmup=True)], 8, 12).action is Action.START


def test_every_set_at_rep_max_adds_the_increment() -> None:
    hit = [session("80", 12, 12, 12) + session("40", 5, warmup=True)]
    assert suggest(hit, 8, 12, planned_sets=3) == Suggestion(Action.INCREASE, D("82.5"), D(80))
    assert suggest(hit, 8, 12, planned_sets=3, lower_body=True).weight_kg == D(85)
    custom = Rules(increment_kg=D(1), lower_body_increment_kg=D("2.5"))
    assert suggest(hit, 8, 12, rules=custom).weight_kg == D(81)
    assert suggest(hit, 8, 12, lower_body=True, rules=custom).weight_kg == D("82.5")


def test_fewer_sets_than_planned_is_not_a_full_hit() -> None:
    assert suggest([session("80", 12, 12)], 8, 12, planned_sets=3).action is Action.HOLD


def test_within_the_range_holds() -> None:
    assert suggest([session("80", 12, 11, 10)], 8, 12) == Suggestion(Action.HOLD, D(80), D(80))


def test_missing_rep_min_once_holds() -> None:
    history = [session("80", 8, 7, 6), session("77.5", 10, 10, 9)]
    assert suggest(history, 8, 12) == Suggestion(Action.HOLD, D(80), D(80))


def test_missing_rep_min_twice_in_a_row_deloads_ten_percent() -> None:
    history = [session("80", 8, 7, 6), session("80", 7, 6, 6)]
    # 80 * 0.9 = 72 → rounded down to a 1.25 step: 71.25.
    assert suggest(history, 8, 12) == Suggestion(Action.DELOAD, D("71.25"), D(80))
    assert suggest([session("100", 4), session("100", 3)], 5, 5).weight_kg == D(90)


def test_heaviest_working_set_is_the_session_weight() -> None:
    assert suggest([session("80", 12) + session("85", 12)], 8, 12).weight_kg == D("87.5")


def test_manual_progression_and_bodyweight_keep_the_weight() -> None:
    hit = [session("80", 12, 12, 12)]
    assert suggest(hit, 8, 12, auto=False) == Suggestion(Action.HOLD, D(80), D(80))
    pull_ups = [session("0", 12, 12, 12)]
    assert suggest(pull_ups, 8, 12) == Suggestion(Action.HOLD, D(0), D(0))


def test_an_engine_s_weight_is_the_suggestion() -> None:
    """P9.5, ADR 0045: `planned_kg`, the weight an approved proposal set, comes before what the
    history says; the action compares it with the last weight."""
    hit = [session("80", 12, 12, 12)]  # by itself: increase to 82.5
    assert suggest(hit, 8, 12, planned_kg=D(72)) == Suggestion(Action.DELOAD, D(72), D(80))
    assert suggest(hit, 8, 12, planned_kg=D(85)) == Suggestion(Action.INCREASE, D(85), D(80))
    assert suggest(hit, 8, 12, planned_kg=D(80)) == Suggestion(Action.HOLD, D(80), D(80))


def test_an_engine_s_weight_holds_for_manual_progression_and_bodyweight_too() -> None:
    hit = [session("80", 12, 12, 12)]
    manual = suggest(hit, 8, 12, auto=False, planned_kg=D(75))
    assert manual == Suggestion(Action.DELOAD, D(75), D(80))
    pull_ups = [session("0", 12, 12, 12)]
    assert suggest(pull_ups, 8, 12, planned_kg=D(5)) == Suggestion(Action.INCREASE, D(5), D(0))


def test_without_history_the_start_weight_stands() -> None:
    """It is the engine's own weight then: the engine wrote it into the program."""
    first = suggest([], 8, 12, start_weight_kg=D(60), planned_kg=D(60))
    assert first == Suggestion(Action.START, D(60), None)


def test_the_deload_weight_is_ten_percent_less_rounded_down() -> None:
    assert deload_weight(D(100), Rules()) == D(90)
    assert deload_weight(D(80), Rules()) == D("71.25")  # 72 is no multiple of 1.25
    half = Rules(deload_factor=D("0.5"), round_to_kg=D(10))
    assert deload_weight(D(50), half) == D(20)
