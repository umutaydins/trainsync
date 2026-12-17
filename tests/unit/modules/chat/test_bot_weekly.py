"""P9.9, ADR 0048: the week in the chat, from the API's answers. Pure. Against the real ones:
tests/integration/modules/chat/test_week_messages.py."""

# Turkish words below: the dotless i (U+0131) is a letter here, not a confusable.
# ruff: noqa: RUF001

import random
from copy import deepcopy
from typing import Any

import pytest

from trainsync.core.settings import BotLang, BotTone
from trainsync.modules.body.schemas import TrendOut
from trainsync.modules.chat.common import Reply
from trainsync.modules.chat.weekly import GoalState, Week, weekly_message
from trainsync.modules.coach.categories import Category
from trainsync.modules.coach.lines import MemoryRecentStore, load_pack
from trainsync.modules.coach.mode import CoachMode, MemorySoftModeStore
from trainsync.modules.coach.packs import PACKS, Key, Messages
from trainsync.modules.coach.savage_progress import EN_MAX
from trainsync.modules.coach.voice import CoachVoice
from trainsync.modules.stats.examples import PROGRESS_EXAMPLE
from trainsync.modules.stats.goal_schemas import GoalProgressOut
from trainsync.modules.stats.totals import SUMMARY_EXAMPLE, StatsSummary

Body = dict[str, Any]


def pair(value: float | None, previous: float | None) -> Body:
    """As the API compares two periods."""
    if value is None or previous is None:
        return {"value": value, "previous": previous, "change": None, "change_pct": None}
    pct = round((value - previous) / previous * 100, 1) if previous else None
    return {"value": value, "previous": previous, "change": value - previous, "change_pct": pct}


def summary(period: str = "last_week", **changes: Any) -> Body:
    """The week of the 7th of December 2026 in the numbers of the plan's example; `changes` by the
    path of a field (`nutrition__avg_kcal`)."""
    days = ("2026-12-07", "2026-12-13") if period == "last_week" else ("2026-12-14", "2026-12-16")
    body = deepcopy({**SUMMARY_EXAMPLE, **PROGRESS_EXAMPLE})
    body |= {"period": period, "window": {"from": days[0], "to": days[1], "days": 7}}
    endurance, strength, consistency = body["endurance"], body["strength"], body["consistency"]
    endurance["totals"] |= {
        "count": pair(5, 6),
        "distance_m": pair(61_200, 70_000),
        "moving_time_s": pair(13_320, 15_900),
    }
    endurance["by_group"] = [
        {**endurance["by_group"][0], "group": "ride", "distance_m": pair(36_900, 43_000)},
        {
            **endurance["by_group"][0],
            "group": "run",
            "count": pair(3, 4),
            "distance_m": pair(24_300, 27_000),
            "moving_time_s": pair(7_500, 8_100),
        },
    ]
    strength |= {
        "sessions": pair(3, 4),
        "sets": pair(52, 66),
        "tonnage_kg": pair(21_480, 26_850),
        "pr_count": pair(1, 2),
    }
    strength["adherence"] |= {
        "planned_sessions": 4,
        "done_sessions": 2,
        "planned_sets": 68,
        "done_sets": 35,
    }
    consistency |= {"active_days": pair(5, 6), "training_streak_weeks": 9, "sick_days": 0}
    body["nutrition"] |= {"avg_kcal": pair(2310.4, 2400), "kcal_target": 2250}
    for path, value in changes.items():
        *parents, name = path.split("__")
        place = body
        for parent in parents:
            place = place[parent]
        place[name] = value
    return body


def trend(**changes: Any) -> Body:
    latest = {"date": "2026-12-14", "weight_kg": 79.0, "trend_kg": 79.42}
    return {
        "timezone": "Europe/Istanbul",
        "from": "2026-09-16",
        "to": "2026-12-14",
        "alpha": 0.1,
        "latest": latest,
        "change_7d_kg": -0.31,
        "change_28d_kg": -1.2,
        "points": [latest],
        "lean_mass": [],
        **changes,
    }


def goal(kind: str = "weight", exercise: str | None = None, **changes: Any) -> GoalState:
    body = {
        "goal_id": 7,
        "kind": kind,
        "unit": "kg",
        "as_of": "2026-12-14",
        "status": "ok",
        "target": 75.0,
        "target_date": None,
        "start": 83.31,
        "current": 79.42,
        "progress_pct": 46.8,
        "rate_per_week": -0.3,
        "projected_value": None,
        "projected_date": None,
        "on_track": None,
        "points": [{"date": "2026-12-14", "value": 79.42}],
        **changes,
    }
    return GoalState(GoalProgressOut.model_validate(body), exercise)


BENCH = {"start": 88.0, "current": 92.5, "target": 100.0, "progress_pct": 37.5}
RUNNING = {"start": 20.02, "current": 24.3, "target": 30.0, "progress_pct": 42.9}


async def message(
    body: Body | None = None,
    scale: Body | None = None,
    goals: list[GoalState] | None = None,
    *,
    lang: BotLang = "en",
    tone: BotTone = "neutral",
    title: Key = Key.DIGEST_WEEK,
    voice: CoachVoice | None = None,
) -> Reply:
    week = Week(
        StatsSummary.model_validate(body or summary()),
        TrendOut.model_validate(scale or trend()),
        goals if goals is not None else [goal()],
    )
    msg = Messages(PACKS[tone, lang], random.Random(1))
    return await weekly_message(week, title, msg, voice)


# ---------------------------------------------------------------- whole messages


async def test_monday_s_message_word_for_word() -> None:
    """Training, the verdict in the coach's voice, and apart from it the neutral block."""
    goals = [goal(), goal("e1rm", "Bench Press", **BENCH), goal("running_km", **RUNNING)]
    reply = await message(goals=goals, tone="hardcore")
    assert reply.text == (
        "Your week (7-13 Dec)\n"
        "🏃 5 activities · 61.2 km · 3h 42m ▼16%\n"
        "👟 Running: 24.3 km ▼10%\n"
        "🏋️ Workouts 3 · sets 52 · 21,480 kg ▼20%\n"
        "🗓️ By your program as it is now: 2 done, 4 planned\n"
        "🏆 New records: 1\n"
        "📅 Active days 5 · streak 9 wk\n"
        "\n"
        "Down 18% from before. Pick it back up, starting today.\n"
        "\n"
        "Scale, food and goals\n"
        "⚖️ Scale trend 79.42 kg, -0.31 kg in 7 days\n"
        "🍽️ 2310 kcal a day (target now 2250)\n"
        "🎯 Scale trend: 79.42 kg → 75 kg, 46% of the way\n"
        "🎯 Bench Press, estimated 1RM: 92.5 kg → 100 kg, 37% of the way\n"
        "🎯 Running, last full week: 24.3 km → 30 km, 42% of the way"
    )
    assert (reply.plain, reply.keyboard) == (False, None)


async def test_the_same_week_in_turkish_without_a_verdict() -> None:
    goals = [goal(), goal("e1rm", "Bench Press", **BENCH), goal("running_km", **RUNNING)]
    reply = await message(goals=goals, lang="tr")
    assert reply.text == (
        "Haftan (7-13 Ara)\n"
        "🏃 5 aktivite · 61.2 km · 3h 42m ▼16%\n"
        "👟 Koşu: 24.3 km ▼10%\n"
        "🏋️ 3 antrenman · 52 set · 21,480 kg ▼20%\n"
        "🗓️ Programının şimdiki hâline göre: 2 yapıldı, 4 planlandı\n"
        "🏆 Yeni rekor: 1\n"
        "📅 5 aktif gün · seri 9 hafta\n"
        "\n"
        "Tartı, yemek ve hedefler\n"
        "⚖️ Tartı eğilimi 79.42 kg, 7 günde -0.31 kg\n"
        "🍽️ günde 2310 kcal (şu anki hedef 2250)\n"
        "🎯 Tartı eğilimi: 79.42 kg → 75 kg, yolun %46 kadarı\n"
        "🎯 Bench Press, tahmini 1RM: 92.5 kg → 100 kg, yolun %37 kadarı\n"
        "🎯 Koşu, son tam hafta: 24.3 km → 30 km, yolun %42 kadarı"
    )


@pytest.mark.parametrize(
    ("lang", "title", "plan"),
    [
        (
            "en",
            "This week (14-16 Dec)",
            "🗓️ By your program as it is now, up to today: 2 done, 4 planned",
        ),
        (
            "tr",
            "Bu hafta (14-16 Ara)",
            "🗓️ Programının şimdiki hâline göre, bugüne kadar: 2 yapıldı, 4 planlandı",
        ),
    ],
)
async def test_a_week_that_still_runs_is_counted_up_to_today(
    lang: BotLang, title: str, plan: str
) -> None:
    """A program of four days has no four planned ones on a Wednesday."""
    reply = await message(summary("week"), lang=lang, title=Key.PERIOD_WEEK)
    lines = reply.text.splitlines()
    assert (lines[0], lines[4]) == (title, plan)


# ---------------------------------------------------------------- a line for each number there is


async def lines(body: Body | None = None, **kwargs: Any) -> list[str]:
    return (await message(body, **kwargs)).text.splitlines()


NO_ACTIVITY = {
    "endurance__totals__count": pair(0, 6),
    "endurance__by_group": [],
}
NO_WORKOUT = {"strength__sessions": pair(0, 4)}


@pytest.mark.parametrize(
    ("changes", "gone"),
    [
        pytest.param(NO_ACTIVITY, ("🏃", "👟"), id="no activity"),
        pytest.param(
            {"endurance__by_group": summary()["endurance"]["by_group"][:1]}, ("👟",), id="no run"
        ),
        pytest.param({"endurance__totals__count": pair(3, 6)}, ("👟",), id="nothing but runs"),
        pytest.param(NO_WORKOUT, ("🏋️",), id="no workout"),
        pytest.param({"strength__adherence": None}, ("🗓️",), id="no active program"),
        pytest.param(
            {"strength__adherence__planned_sessions": 0}, ("🗓️",), id="nothing planned in the week"
        ),
        pytest.param({"strength__pr_count": pair(0, 2)}, ("🏆",), id="no record"),
        pytest.param({"consistency__active_days": pair(0, 2)}, ("📅",), id="no active day"),
        pytest.param({"nutrition__avg_kcal": pair(None, 2400)}, ("🍽️",), id="no food"),
    ],
)
async def test_a_line_without_its_number_is_left_out(changes: Body, gone: tuple[str, ...]) -> None:
    marks = [line.partition(" ")[0] for line in await lines()]
    left = [line.partition(" ")[0] for line in await lines(summary(**changes))]
    assert set(gone) <= set(marks)
    assert left == [mark for mark in marks if mark not in gone]


async def test_calories_without_a_target() -> None:
    assert "🍽️ 2310 kcal a day" in await lines(summary(nutrition__kcal_target=None))


@pytest.mark.parametrize(
    ("lang", "text"),
    [
        ("en", "No workout or activity logged in this period."),
        ("tr", "Bu dönemde kayıtlı antrenman ya da aktivite yok."),
    ],
)
async def test_a_week_of_food_alone_is_not_one_without_a_log(lang: BotLang, text: str) -> None:
    """`/stats` says that nothing was logged; that is not true of a week with a food log."""
    body = summary(
        **NO_ACTIVITY,
        **NO_WORKOUT,
        consistency__active_days=pair(0, 5),
        strength__pr_count=pair(0, 2),
        strength__adherence=None,
    )
    found = await lines(body, lang=lang)
    assert found[1:3] == [text, ""]
    assert any("2310 kcal" in line for line in found)


async def test_a_week_with_training_does_not_say_there_was_none() -> None:
    for changes in (NO_ACTIVITY, NO_WORKOUT):
        assert "No workout" not in "\n".join(await lines(summary(**changes)))


async def test_without_a_number_for_it_the_neutral_block_has_no_heading() -> None:
    body = summary(nutrition__avg_kcal=pair(None, 2400))
    found = await lines(body, scale=trend(latest=None, change_7d_kg=None), goals=[])
    assert found[-1] == "📅 Active days 5 · streak 9 wk"
    assert (await lines(body, goals=[]))[-3:] == [
        "",
        "Scale, food and goals",
        "⚖️ Scale trend 79.42 kg, -0.31 kg in 7 days",
    ]


# ---------------------------------------------------------------- the scale


def weighed(day: str) -> Body:
    return {"date": day, "weight_kg": 79.0, "trend_kg": 79.42}


@pytest.mark.parametrize(
    ("changes", "line"),
    [
        pytest.param(
            {"latest": weighed("2026-12-08")},
            "⚖️ Scale trend 79.42 kg, -0.31 kg in 7 days",
            id="six days ago",
        ),
        pytest.param({"latest": weighed("2026-12-07")}, None, id="seven days ago"),
        pytest.param({"latest": None, "change_7d_kg": None}, None, id="never"),
        pytest.param({"change_7d_kg": None}, "⚖️ Scale trend 79.42 kg", id="nothing to compare"),
        pytest.param({"change_7d_kg": 0.2}, "⚖️ Scale trend 79.42 kg, +0.2 kg in 7 days", id="more"),
        pytest.param({"change_7d_kg": 0.0}, "⚖️ Scale trend 79.42 kg, 0 kg in 7 days", id="same"),
    ],
)
async def test_the_trend_of_the_scale(changes: Body, line: str | None) -> None:
    """None without a weigh-in in the last 7 days: the API carries the last trend forward."""
    found = [text for text in await lines(scale=trend(**changes)) if text.startswith("⚖️")]
    assert found == ([] if line is None else [line])


# ---------------------------------------------------------------- the goals


@pytest.mark.parametrize(
    ("state", "english", "turkish"),
    [
        pytest.param(
            goal(),
            "Scale trend: 79.42 kg → 75 kg, 46% of the way",
            "Tartı eğilimi: 79.42 kg → 75 kg, yolun %46 kadarı",
            id="the scale",
        ),
        pytest.param(
            goal("body_fat_pct", current=18.5, target=15.0),
            "BF trend: 18.5% → 15%, 46% of the way",
            "Yağ oranı eğilimi: %18.5 → %15, yolun %46 kadarı",
            id="the share of fat",
        ),
        pytest.param(
            goal("e1rm", "Bench Press", **BENCH),
            "Bench Press, estimated 1RM: 92.5 kg → 100 kg, 37% of the way",
            "Bench Press, tahmini 1RM: 92.5 kg → 100 kg, yolun %37 kadarı",
            id="a lift",
        ),
        pytest.param(
            goal("weekly_volume", current=21480.0, target=25000.0),
            "Volume, last full week: 21,480 kg → 25,000 kg, 46% of the way",
            "Hacim, son tam hafta: 21,480 kg → 25,000 kg, yolun %46 kadarı",
            id="volume",
        ),
        pytest.param(
            goal("running_km", **RUNNING),
            "Running, last full week: 24.3 km → 30 km, 42% of the way",
            "Koşu, son tam hafta: 24.3 km → 30 km, yolun %42 kadarı",
            id="running",
        ),
        pytest.param(
            goal(status="achieved", current=74.9, progress_pct=101.2),
            "Scale trend: 74.9 kg, goal of 75 kg reached",
            "Tartı eğilimi: 74.9 kg, 75 kg hedefine ulaşıldı",
            id="reached",
        ),
        pytest.param(
            goal(status="ok", current=75.0, progress_pct=100.0),
            "Scale trend: 75 kg → 75 kg, 99% of the way",
            "Tartı eğilimi: 75 kg → 75 kg, yolun %99 kadarı",
            id="100.0 by rounding, not reached",
        ),
        pytest.param(
            goal(progress_pct=0.0),
            "Scale trend: 79.42 kg → 75 kg, 0% of the way",
            "Tartı eğilimi: 79.42 kg → 75 kg, yolun %0 kadarı",
            id="at the start",
        ),
        pytest.param(
            goal(progress_pct=-0.1),
            "Scale trend: 79.42 kg → 75 kg",
            "Tartı eğilimi: 79.42 kg → 75 kg",
            id="behind the start",
        ),
        pytest.param(
            goal(status="insufficient_data", start=None, progress_pct=None),
            "Scale trend: 79.42 kg → 75 kg",
            "Tartı eğilimi: 79.42 kg → 75 kg",
            id="without a start",
        ),
    ],
)
async def test_a_goal_s_line(state: GoalState, english: str, turkish: str) -> None:
    for lang, text in (("en", english), ("tr", turkish)):
        found = await lines(goals=[state], lang=lang)
        assert [line for line in found if line.startswith("🎯")] == [f"🎯 {text}"]


@pytest.mark.parametrize(
    ("kind", "name", "unit"),
    [
        ("e1rm", "Bench Press, estimated 1RM", "kg"),
        ("weekly_volume", "Volume, last full week", "kg"),
        ("running_km", "Running, last full week", "km"),
    ],
)
async def test_less_than_before_is_no_way_to_a_goal_of_more(
    kind: str, name: str, unit: str
) -> None:
    """The API takes a target below the start for a way down, whatever the kind. Set after a week
    of 30, a goal of 25 would be "reached" by 5, and 28 would be "40% of the way"."""
    below = {"start": 30.0, "target": 25.0}
    reached = goal(kind, "Bench Press", **below, status="achieved", current=5.0, progress_pct=500.0)
    on_the_way = goal(kind, "Bench Press", **below, current=28.0, progress_pct=40.0)
    up = goal(kind, "Bench Press", start=25.0, target=25.0, status="achieved", current=26.0)
    found = await lines(goals=[reached, on_the_way, up])
    assert [line for line in found if line.startswith("🎯")] == [
        f"🎯 {name}: 5 {unit} → 25 {unit}",
        f"🎯 {name}: 28 {unit} → 25 {unit}",
        f"🎯 {name}: 26 {unit}, goal of 25 {unit} reached",
    ]


@pytest.mark.parametrize(
    ("current", "status", "line"),
    [
        pytest.param(116.67, "ok", "116.67 kg, goal of 100 kg reached", id="past it"),
        pytest.param(116.67, "insufficient_data", "116.67 kg, goal of 100 kg reached", id="once"),
        pytest.param(100.0, "achieved", "100 kg, goal of 100 kg reached", id="on it"),
        # 100.004 is past it to the API, which answers 100.0.
        pytest.param(100.0, "ok", "100 kg, goal of 100 kg reached", id="on it by rounding"),
        pytest.param(99.4, "ok", "99.4 kg → 100 kg", id="short of it"),
    ],
)
@pytest.mark.parametrize(
    ("kind", "name"),
    [
        ("e1rm", "Bench Press, estimated 1RM"),
        ("weekly_volume", "Volume, last full week"),
        ("running_km", "Running, last full week"),
    ],
)
async def test_a_goal_of_more_without_a_start_is_reached_from_its_target_on(
    kind: str, name: str, current: float, status: str, line: str
) -> None:
    """J3: set before the first value, it has no start, and the API takes it for a way down once it
    is passed: `ok`, or `insufficient_data` with one value alone."""
    state = goal(
        kind,
        "Bench Press",
        start=None,
        progress_pct=None,
        target=100.0,
        current=current,
        status=status,
    )
    if kind == "running_km":
        line = line.replace("kg", "km")
    if kind == "weekly_volume":  # whole kilograms
        line = line.replace("116.67", "117").replace("99.4", "99")
    found = await lines(goals=[state])
    assert [text for text in found if text.startswith("🎯")] == [f"🎯 {name}: {line}"]


@pytest.mark.parametrize(
    ("kind", "line"),
    [("weight", "Scale trend: 79.5 kg → 75 kg"), ("body_fat_pct", "BF trend: 79.5% → 75%")],
)
async def test_a_goal_that_can_go_down_is_not_reached_above_its_target(
    kind: str, line: str
) -> None:
    """Without a start too: there the API's `ok` is right."""
    state = goal(kind, start=None, progress_pct=None, status="ok", current=79.5, target=75.0)
    found = await lines(goals=[state])
    assert [text for text in found if text.startswith("🎯")] == [f"🎯 {line}"]


@pytest.mark.parametrize(
    "state",
    [
        pytest.param(goal(points=[]), id="carried forward"),
        pytest.param(goal(status="insufficient_data", current=None), id="no value"),
        pytest.param(goal(points=[], status="achieved", current=74.0), id="reached long ago"),
        pytest.param(GoalState(None), id="an error kept it"),
    ],
)
async def test_a_goal_without_a_value_of_the_last_weeks_is_left_out(state: GoalState) -> None:
    """The API keeps the last trend for ever: one of two months ago is not where the user stands."""
    found = await lines(goals=[state, goal("running_km", **RUNNING)])
    assert [line for line in found if line.startswith("🎯")] == [
        "🎯 Running, last full week: 24.3 km → 30 km, 42% of the way"
    ]


@pytest.mark.parametrize(
    ("shown", "silent", "more"),
    [(5, 0, None), (5, 1, None), (6, 0, 1), (6, 1, 2), (8, 0, 3)],
)
async def test_at_most_five_goals_and_how_many_more_there_are(
    shown: int, silent: int, more: int | None
) -> None:
    """Of every active goal that is not shown, also one without a value."""
    goals = [goal(points=[])] * silent
    goals += [goal("e1rm", f"Lift {n}", **BENCH) for n in range(shown)]
    for lang, text in (("en", "… and more goals: {}"), ("tr", "… ve {} hedef daha")):
        found = await lines(goals=goals, lang=lang)
        told = [line for line in found if line.startswith(("🎯", "…"))]
        assert [line.split(",")[0] for line in told[:5]] == [f"🎯 Lift {n}" for n in range(5)]
        assert told[5:] == ([] if more is None else [text.format(more)])
        assert found[-1] == told[-1]


# ---------------------------------------------------------------- the coach and the neutral block


def savage(msg: Messages) -> CoachVoice:
    return CoachVoice(
        msg=msg,
        mode=CoachMode(configured=True, soft=MemorySoftModeStore()),
        pack=load_pack(None, "en"),
        recent=MemoryRecentStore(),
        rng=random.Random(4),
        profanity="max",
    )


@pytest.mark.parametrize("lang", ["en", "tr"])
async def test_the_neutral_block_is_the_same_in_every_tone_and_comes_last(lang: BotLang) -> None:
    heading = "\n\nScale, food and goals\n" if lang == "en" else "\n\nTartı, yemek ve hedefler\n"
    parts = [
        (await message(lang=lang, tone=tone)).text.partition(heading)
        for tone in ("neutral", "hardcore")
    ]
    assert parts[0][2] == parts[1][2] != ""
    training = parts[1][0].splitlines()
    assert training[-2:-1] == [""]  # the verdict stands in the part before it
    assert not any(mark in parts[1][0] for mark in ("⚖️", "🍽️", "🎯"))


async def test_a_savage_verdict_stays_in_the_part_on_training() -> None:
    msg = Messages(PACKS["hardcore", "en"], random.Random(1))
    reply = await message(tone="hardcore", voice=savage(msg))
    training, _, block = reply.text.partition("\n\nScale, food and goals\n")
    assert training.splitlines()[-1] in EN_MAX[Category.PROGRESS_DOWN]
    assert block == (await message()).text.partition("\n\nScale, food and goals\n")[2]


@pytest.mark.parametrize(
    ("days", "moving", "verdict"),
    [
        pytest.param(0, 13_320, None, id="no sick day"),
        pytest.param(2, 13_320, "You were sick or injured", id="sick, and less training"),
        pytest.param(1, 40_000, None, id="sick, and more training"),
    ],
)
async def test_a_week_with_a_sick_day_gets_no_opener(
    days: int, moving: int, verdict: str | None
) -> None:
    body = summary(
        consistency__sick_days=days, endurance__totals__moving_time_s=pair(moving, 15_900)
    )
    reply = await message(body, tone="hardcore")
    assert reply.plain is (days > 0)
    assert verdict is None or verdict in reply.text
