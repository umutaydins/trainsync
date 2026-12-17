"""P9.7, ADR 0047: what is sent to the provider for an explanation, against lists written by hand
from the brief's Q5: one case for each reason, one for each kind of change, and the names, dates and
body weights that stay. Pure.
"""

import json
from typing import Any

import pytest

from tests.support.reviews import ID, LIBRARY
from trainsync.modules.proposals.changes import stored_changes, stored_reasons
from trainsync.modules.proposals.llm import explanation_facts as facts
from trainsync.modules.proposals.llm.explanation_facts import explanation_facts
from trainsync.modules.proposals.llm.numbers import named, sent
from trainsync.modules.proposals.llm.prompt import EXPLANATION_PROMPT

SQUAT, BENCH, ROW = ID["back-squat"], ID["bench-press"], ID["barbell-row"]
MINE = 900  # an exercise of the user's own: its name is not among those given
NAMES = {lift.id: lift.name for lift in LIBRARY.values()}


def entry(kind: str, **fields: Any) -> dict[str, Any]:
    return {"type": kind, "day_index": 0, "position": 0, **fields}


def sets(exercise_id: int, before: int, after: int) -> dict[str, Any]:
    return entry("sets_changed", exercise_id=exercise_id, before=before, after=after)


def weight(exercise_id: int, before: float | None, after: float | None) -> dict[str, Any]:
    return entry("weight_changed", exercise_id=exercise_id, before=before, after=after)


def dose(exercise_id: int, kg: float | None = None) -> dict[str, Any]:
    """3 x 8-12 with 90 s of rest."""
    return {
        "exercise_id": exercise_id,
        "sets": 3,
        "rep_min": 8,
        "rep_max": 12,
        "rest_seconds": 90,
        "start_weight_kg": kg,
        "progression": "double",
    }


def message(
    reasons: list[dict[str, Any]], *changes: tuple[int, dict[str, Any]], lang: str = "en"
) -> dict[str, Any]:
    """What is sent for these changes, each with its reason's place."""
    stored = [{"change": change, "reason": reason, "minor": False} for reason, change in changes]
    sent_for = explanation_facts(
        stored_changes(stored),
        stored_reasons([{"atomic": False, **reason} for reason in reasons]),
        NAMES,
        lang,  # type: ignore[arg-type]
    )
    answer: dict[str, Any] = json.loads(sent_for)
    return answer


# ---------------------------------------------------------------- the reasons

A_SET_LESS = sets(SQUAT, 4, 3)
SENT_SET_LESS = {
    "change": "sets_changed",
    "exercise": "Back Squat",
    "before": 4,
    "after": 3,
    "difference": 1,
}


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        pytest.param(
            {
                "rule": "stalled_lift",
                "exercise_id": BENCH,
                "weight_kg": 80.0,
                "reps": [[5, 5, 5], [5, 5, 5], [5, 5, 4]],
                "action": "reps",
                "to_kg": 72.5,
            },
            {
                "why": facts.WHY_STALLED_REPS,
                "exercise": "Bench Press",
                "last_session_top_weight_kg": 80.0,
                "sessions": 3,
                "reps_by_session": [
                    {"sets": 3, "reps": [5, 5, 5]},
                    {"sets": 3, "reps": [5, 5, 5]},
                    {"sets": 3, "reps": [5, 5, 4]},
                ],
            },
            id="stalled, another range",
        ),
        pytest.param(
            {
                "rule": "stalled_lift",
                "exercise_id": BENCH,
                "weight_kg": 80.0,
                "reps": [[15]],
                "action": "swap",
            },
            {
                "why": facts.WHY_STALLED_SWAP,
                "exercise": "Bench Press",
                "last_session_top_weight_kg": 80.0,
                "sessions": 1,
                "reps_by_session": [{"sets": 1, "reps": [15]}],
            },
            id="stalled, another exercise",
        ),
        pytest.param(
            {
                "rule": "deload",
                "exercise_id": SQUAT,
                "trigger": "rpe",
                "rep_min": 3,
                "reps": [[5, 5], [4, 4, 4]],
                "e1rm_kg": [116.67, 113.33],
                "average_rpe": 9.5,
                "from_kg": 100.0,
                "to_kg": 90.0,
            },
            {
                "why": facts.WHY_DELOAD_RPE,
                "exercise": "Back Squat",
                "last_session_top_weight_kg": 100.0,
                "sessions": 2,
                "reps_by_session": [{"sets": 2, "reps": [5, 5]}, {"sets": 3, "reps": [4, 4, 4]}],
                "planned_rep_min": 3,
                "estimated_one_rep_max_kg": {"before": 116.67, "after": 113.33, "difference": 3.34},
                "average_rpe": 9.5,
            },
            id="a deload, by the RPE",
        ),
        pytest.param(
            {
                "rule": "deload",
                "exercise_id": SQUAT,
                "trigger": "missed_rep_min",
                "rep_min": 6,
                "reps": [[6, 5], [5, 5]],
                "from_kg": 100.0,
                "to_kg": 90.0,
            },
            {
                "why": facts.WHY_DELOAD_MISSED,
                "exercise": "Back Squat",
                "last_session_top_weight_kg": 100.0,
                "sessions": 2,
                "reps_by_session": [{"sets": 2, "reps": [6, 5]}, {"sets": 2, "reps": [5, 5]}],
                "planned_rep_min": 6,
            },
            id="a deload, by the reps",
        ),
        pytest.param(
            {"rule": "deload_end", "exercise_id": SQUAT, "proposal_id": 4711},
            {"why": facts.WHY_DELOAD_END, "exercise": "Back Squat"},
            id="the end of a deload",
        ),
        pytest.param(
            {
                "rule": "overperformance",
                "exercise_id": ROW,
                "rep_max": 10,
                "reps": [[12, 12], [13, 12]],
                "from_kg": 100.0,
                "to_kg": 105.0,
            },
            {
                "why": facts.WHY_OVERPERFORMANCE,
                "exercise": "Barbell Row",
                "last_session_top_weight_kg": 100.0,
                "sessions": 2,
                "reps_by_session": [{"sets": 2, "reps": [12, 12]}, {"sets": 2, "reps": [13, 12]}],
                "planned_rep_max": 10,
            },
            id="overperformance",
        ),
        pytest.param(
            {
                "rule": "low_adherence",
                "weeks": [
                    {"week_start": "2026-11-30", "planned": 4, "done": 2},
                    {"week_start": "2026-12-07", "planned": 3, "done": 1},
                ],
                "action": "fewer_days",
                "days_per_week": 4,
            },
            {
                "why": facts.WHY_FEWER_DAYS,
                "weeks": [
                    {"planned_days": 4, "trained_days": 2},
                    {"planned_days": 3, "trained_days": 1},
                ],
                "days_per_week": {"before": 4, "after": 3, "difference": 1},
            },
            id="low adherence, a day less",
        ),
        pytest.param(
            {
                "rule": "low_adherence",
                "weeks": [{"week_start": "2026-11-30", "planned": 2, "done": 0}],
                "action": "shorter_sessions",
                "days_per_week": 2,
            },
            {
                "why": facts.WHY_SHORTER_SESSIONS,
                "weeks": [{"planned_days": 2, "trained_days": 0}],
                "days_per_week": {"before": 2, "after": 2, "difference": 0},
            },
            id="low adherence, shorter sessions",
        ),
        # Neither the trend weight nor the goal, its id or its target.
        pytest.param(
            {
                "rule": "goal_volume_cut",
                "goal_id": 4711,
                "trend_kg": 81.3,
                "target_kg": 74.6,
                "strength_change_pct": -5.9,
            },
            {"why": facts.WHY_VOLUME_CUT, "strength_change_percent": -5.9},
            id="a volume cut",
        ),
        pytest.param(
            {"rule": "template_switch", "goal_id": 4711, "exercise_id": BENCH},
            {"why": facts.WHY_TEMPLATE_SWITCH, "exercise": "Bench Press"},
            id="a strength program",
        ),
        pytest.param(
            {"rule": "volume_rebalance", "muscle": "chest", "weekly_sets": 5, "bound": 6},
            {"why": facts.WHY_FEW_SETS, "muscle": "chest", "weekly_sets": 5, "bound": 6},
            id="few sets a week",
        ),
        pytest.param(
            {"rule": "volume_rebalance", "muscle": "chest", "weekly_sets": 26, "bound": 24},
            {"why": facts.WHY_MANY_SETS, "muscle": "chest", "weekly_sets": 26, "bound": 24},
            id="many sets a week",
        ),
        pytest.param(
            {
                "rule": "llm_draft",
                "exercise_id": ROW,
                "muscle": "back",
                "weekly_sets_before": 12,
                "weekly_sets_after": 14,
                "from_kg": 62.5,
            },
            {
                "why": facts.WHY_DRAFT,
                "exercise": "Barbell Row",
                "muscle": "back",
                "last_session_top_weight_kg": 62.5,
                "weekly_sets": {"before": 12, "after": 14, "difference": 2},
            },
            id="a draft",
        ),
    ],
)
def test_a_reason_is_a_fixed_sentence_and_these_numbers(
    reason: dict[str, Any], expected: dict[str, Any]
) -> None:
    assert message([reason], (0, A_SET_LESS)) == {
        "language": "English",
        "reasons": [{**expected, "changes": [SENT_SET_LESS]}],
    }


# ---------------------------------------------------------------- the changes

A_DAY = {
    "name": "Moda with Deniz",
    "weekday": 4,
    "start_time": "18:05:00",
    "exercises": [dose(BENCH)],
}
SENT_DOSE = {"sets": 3, "rep_min": 8, "rep_max": 12, "rest_seconds": 90}
END = {"rule": "deload_end", "exercise_id": SQUAT, "proposal_id": 9}


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        # What the user named, a schedule, an order and a whole day: their kind alone.
        ({"type": "program_renamed", "before": "Deniz", "after": "Ayşe"}, {}),
        (entry("day_renamed", before="Moda", after="Deniz"), {}),
        (
            entry(
                "day_rescheduled",
                before={"weekday": 1, "start_time": None},
                after={"weekday": 2, "start_time": "18:05:00"},
            ),
            {},
        ),
        (entry("exercises_reordered", before=[20, 1], after=[1, 20]), {}),
        (entry("day_added", day=A_DAY), {}),
        (entry("day_removed", day=A_DAY), {}),
        (
            {"type": "goal_changed", "before": "hypertrophy", "after": "strength"},
            {"before": "hypertrophy", "after": "strength"},
        ),
        ({"type": "weeks_changed", "before": 8, "after": 12}, {"before": 8, "after": 12}),
        (
            entry("exercise_added", exercise=dose(ROW, 61.5)),
            {"after": {"exercise": "Barbell Row", **SENT_DOSE}},
        ),
        (
            entry("exercise_removed", exercise=dose(MINE, 61.5)),
            {"before": {"exercise": "custom exercise", **SENT_DOSE}},
        ),
        (
            entry("exercise_swapped", before=dose(MINE, 61.5), after=dose(ROW)),
            {
                "before": {"exercise": "custom exercise", **SENT_DOSE},
                "after": {"exercise": "Barbell Row", **SENT_DOSE},
            },
        ),
        (
            sets(MINE, 2, 4),
            {"exercise": "custom exercise", "before": 2, "after": 4, "difference": 2},
        ),
        (
            entry(
                "reps_changed",
                exercise_id=ROW,
                before={"rep_min": 5, "rep_max": 10},
                after={"rep_min": 8, "rep_max": 12},
            ),
            {
                "exercise": "Barbell Row",
                "before": {"rep_min": 5, "rep_max": 10},
                "after": {"rep_min": 8, "rep_max": 12},
                "difference": {"rep_min": 3, "rep_max": 2},
            },
        ),
        (
            entry("rest_changed", exercise_id=ROW, before=180, after=120),
            {"exercise": "Barbell Row", "before": 180, "after": 120, "difference": 60},
        ),
        # No weight was lifted there, as far as the reason knows: the program's own.
        (
            weight(ROW, 60.0, 72.5),
            {"exercise": "Barbell Row", "before": 60.0, "after": 72.5, "difference": 12.5},
        ),
        (weight(ROW, None, 72.5), {"exercise": "Barbell Row", "after": 72.5}),
        (weight(ROW, 60.0, None), {"exercise": "Barbell Row", "before": 60.0}),
        (
            entry("progression_changed", exercise_id=ROW, before="double", after="none"),
            {"exercise": "Barbell Row", "before": "double", "after": "none"},
        ),
    ],
    ids=lambda value: value.get("type") if isinstance(value, dict) else None,
)
def test_a_change_is_its_exercise_and_the_numbers_of_both_sides(
    change: dict[str, Any], expected: dict[str, Any]
) -> None:
    [reason] = message([END], (0, change))["reasons"]
    assert reason["changes"] == [{"change": change["type"], **expected}]


@pytest.mark.parametrize(
    "reason",
    [
        {"rule": "stalled_lift", "weight_kg": 80.0, "reps": [[5]], "action": "reps"},
        {"rule": "deload", "trigger": "rpe", "rep_min": 3, "reps": [[5]], "from_kg": 80.0},
        {"rule": "overperformance", "rep_max": 5, "reps": [[7]], "from_kg": 80.0, "to_kg": 72.5},
        {
            "rule": "llm_draft",
            "muscle": "chest",
            "weekly_sets_before": 9,
            "weekly_sets_after": 9,
            "from_kg": 80.0,
        },
    ],
    ids=lambda reason: reason["rule"],
)
def test_the_weight_before_is_the_one_last_lifted(reason: dict[str, Any]) -> None:
    """The program's start weight, 60 kg, is months old: to someone who lifts 80 kg, 72.5 kg is less
    and not more, and the old number is not sent at all."""
    sent_for = message([{"exercise_id": BENCH, **reason}], (0, weight(BENCH, 60.0, 72.5)))
    [change] = sent_for["reasons"][0]["changes"]
    assert (change["before"], change["after"], change["difference"]) == (80.0, 72.5, 7.5)
    assert 60 not in {float(number) for number in sent(json.dumps(sent_for))}


# ---------------------------------------------------------------- the whole


def test_a_proposal_that_only_takes_a_day_away_sends_no_exercise_and_no_load() -> None:
    """What a review makes of a program of three days that was trained too little. The day has an
    exercise and a load, and neither is sent: the notice above the button says "where there are
    any" of both (`NeutralKey.EXPLAIN_NOTICE`)."""
    fewer_days = {
        "rule": "low_adherence",
        "weeks": [
            {"week_start": "2026-11-30", "planned": 3, "done": 1},
            {"week_start": "2026-12-07", "planned": 3, "done": 0},
        ],
        "action": "fewer_days",
        "days_per_week": 3,
    }
    removed = entry("day_removed", day={**A_DAY, "exercises": [dose(BENCH, 61.5)]})
    assert message([fewer_days], (0, removed)) == {
        "language": "English",
        "reasons": [
            {
                "why": facts.WHY_FEWER_DAYS,
                "weeks": [
                    {"planned_days": 3, "trained_days": 1},
                    {"planned_days": 3, "trained_days": 0},
                ],
                "days_per_week": {"before": 3, "after": 2, "difference": 1},
                "changes": [{"change": "day_removed"}],
            }
        ],
    }


def test_each_change_stands_under_its_reason_and_no_place_is_sent() -> None:
    """Places and ids would be numbers that a text could name."""
    stalled = {
        "rule": "stalled_lift",
        "exercise_id": MINE,
        "weight_kg": 61.5,
        "reps": [[9, 9]],
        "action": "reps",
    }
    changes = [(1, weight(MINE, 60.0, 55.0)), (0, sets(SQUAT, 2, 3)), (1, sets(MINE, 4, 3))]
    for _, change in changes:
        change.update(day_index=17, position=18)
    sent_for = message([END, stalled], *changes, lang="tr")
    assert sent_for["language"] == "Turkish"
    assert [
        (reason["exercise"], [(c["change"], c["after"]) for c in reason["changes"]])
        for reason in sent_for["reasons"]
    ] == [
        ("Back Squat", [("sets_changed", 3)]),
        ("custom exercise", [("weight_changed", 55.0), ("sets_changed", 3)]),
    ]
    numbers = {float(number) for number in sent(json.dumps(sent_for))}
    assert numbers == {1, 2, 3, 4, 6.5, 9, 55, 61.5}


@pytest.mark.parametrize(("count", "listed", "in_all"), [(20, 20, None), (21, 20, 21)])
def test_of_more_than_twenty_changes_the_first_are_sent_and_how_many_there_are(
    count: int, listed: int, in_all: int | None
) -> None:
    reasons = [{**END, "exercise_id": exercise_id} for exercise_id in range(1, count + 1)]
    sent_for = message(reasons, *[(n, sets(n + 1, 2, 3)) for n in range(count)])
    assert sent_for.get("changes_in_all") == in_all
    assert [reason["exercise"] for reason in sent_for["reasons"]] == [
        NAMES[exercise_id] for exercise_id in range(1, listed + 1)
    ]


def test_the_sentences_bring_few_numbers_of_their_own() -> None:
    """Each is one that a text may name without its being one of the proposal's."""
    sentences = {name: text for name, text in vars(facts).items() if name.startswith("WHY_")}
    assert len(sentences) == 13
    assert {
        name: {int(n) for n in found} for name, t in sentences.items() if (found := named(t, "en"))
    } == {
        "WHY_DELOAD_RPE": {2},
        "WHY_DELOAD_MISSED": {2},
        "WHY_OVERPERFORMANCE": {2},
        "WHY_FEWER_DAYS": {2, 60},
        "WHY_SHORTER_SESSIONS": {2, 60},
        "WHY_VOLUME_CUT": {4},
    }


STALLED = (
    "In the last sessions with all the planned sets the top weight was the same, and neither the "
    "best set nor the total reps of the planned sets grew. "
)


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        pytest.param(
            facts.WHY_STALLED_REPS,
            f"{STALLED}A higher rep range gives a new way forward.",
            id="a stall with lighter sets behind the top ones, or of a weight with none below it",
        ),
        pytest.param(
            facts.WHY_STALLED_SWAP,
            f"{STALLED}Another exercise for the same muscle takes its place.",
            id="a stall with more sets than planned",
        ),
        pytest.param(
            facts.WHY_DELOAD_RPE,
            "The estimated one-rep max fell over the last two sessions, and the sets that were "
            "rated in them were very hard on average (RPE). The exercise is made lighter for a "
            "while, so that recovery catches up.",
            id="a deload of which one set was rated",
        ),
        pytest.param(
            facts.WHY_SHORTER_SESSIONS,
            "In each of the last two weeks fewer than 60% of the planned days were trained. The "
            "days stay, with less to do in them.",
            id="a day that is as short as a day gets",
        ),
        pytest.param(
            facts.WHY_VOLUME_CUT,
            "The estimated one-rep max of the main lifts fell within the last four weeks; "
            "`strength_change_percent` is the median of their changes. The exercises in `changes` "
            "get one set less, so that recovery catches up.",
            id="a volume cut while one lift went up and another rule has an exercise",
        ),
        pytest.param(
            facts.WHY_TEMPLATE_SWITCH,
            "The person set a strength goal for this exercise, and the program was built for "
            "muscle growth. It becomes a strength program, with the sets, the reps and the rest "
            "for it.",
            id="a strength program with an exercise of one's own, which keeps its sets",
        ),
        pytest.param(
            facts.WHY_DRAFT,
            "The person asked for changes in their own words, which are not known here. An AI "
            "model drafted this one, and the rules of the app let it stand. With a higher rep "
            "range the app sets a lower weight where a recent session gives it one.",
            id="a draft without a recent session",
        ),
    ],
)
def test_a_sentence_claims_no_more_than_its_rule_checks(sentence: str, expected: str) -> None:
    """Word for word, as each was read against its rule (P9.9): the case is one that the rule takes
    and of which the sentence said too much before."""
    assert sentence == expected


def test_the_weight_is_that_of_the_last_session_alone() -> None:
    """Who follows the app lifts more in the second session: 70 kg, then 72.5 kg. The one weight in
    the reason must not read as that of both."""
    overperformance = {
        "rule": "overperformance",
        "exercise_id": ROW,
        "rep_max": 12,
        "reps": [[14, 14, 14], [15, 14, 14]],
        "from_kg": 72.5,
        "to_kg": 77.5,
    }
    [reason] = message([overperformance], (0, weight(ROW, 70.0, 77.5)))["reasons"]
    assert [name for name in reason if name.endswith("_kg")] == ["last_session_top_weight_kg"]
    assert reason["last_session_top_weight_kg"] == 72.5
    assert all(set(session) == {"sets", "reps"} for session in reason["reps_by_session"])


def test_the_sentence_of_a_volume_cut_names_no_goal() -> None:
    """The typed reason does, and the user sees it; the provider is not told (ADR 0047)."""
    assert not {"goal", "lower", "lose", "diet", "weight"} & set(facts.WHY_VOLUME_CUT.split())


def test_the_instructions_are_the_same_for_everybody() -> None:
    for rule in (
        "at most four short sentences",
        "write it in digits as it stands there",
        "Do not calculate",
        "Not a word about the person's body, food or health.",
    ):
        assert rule in EXPLANATION_PROMPT, rule
    assert "{" not in EXPLANATION_PROMPT
