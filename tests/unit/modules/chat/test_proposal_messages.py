"""P9.9, ADR 0048: a proposal of the weekly review as a chat message. Pure.

Every form of a reason and every kind of change is here word for word, in both languages. The scans
of the packs (`test_bot_messages.py`, `test_neutral_texts.py`) find the templates by themselves.
"""

# Turkish words below: the dotless i (U+0131) is a letter here, not a confusable.
# ruff: noqa: RUF001

from typing import Any, get_args

import pytest

from tests.support.reviews import ID, LIBRARY
from trainsync.core.settings import BotLang, BotTone
from trainsync.integrations.telegram.client import (
    MAX_CALLBACK_DATA,
    MAX_MESSAGE_LEN,
    Button,
    LinkButton,
)
from trainsync.modules.chat.common import Reply
from trainsync.modules.chat.proposal_messages import proposal_message
from trainsync.modules.coach.categories import Category
from trainsync.modules.coach.lines import SAVAGE_MAX
from trainsync.modules.coach.packs import NEUTRAL_TEXTS, PACKS, Messages, NeutralKey
from trainsync.modules.proposals.changes import Reason
from trainsync.modules.proposals.nutrition.changes import (
    ENERGY_REASON_EXAMPLE,
    KCAL_CHANGE_EXAMPLE,
    PROTEIN_CHANGE_EXAMPLE,
    PROTEIN_REASON_EXAMPLE,
)
from trainsync.modules.proposals.schemas import ProposalOut
from trainsync.modules.training.models import Muscle, ProgramGoal
from trainsync.modules.training.program_diff import DiffEntry

BENCH, SQUAT, ROW = ID["bench-press"], ID["back-squat"], ID["barbell-row"]
DUMBBELL_BENCH, CURL, CALF = (
    ID["dumbbell-bench-press"],
    ID["dumbbell-curl"],
    ID["dumbbell-calf-raise"],
)
WEB = "https://dash.example"
LANGS: tuple[BotLang, ...] = ("en", "tr")
Entry = dict[str, Any]
languages = pytest.mark.parametrize("lang", LANGS)
every_pack = pytest.mark.parametrize(("tone", "lang"), list(PACKS))


def named(exercise_id: int, name: str) -> Entry:
    return {
        "id": exercise_id,
        "slug": f"exercise-{exercise_id}",
        "name": name,
        "primary_muscle": "chest",
        "secondary_muscles": [],
        "equipment": "barbell",
        "movement_pattern": None,
        "is_custom": False,
    }


def answered(*firings: tuple[Entry, list[Entry]], **fields: Any) -> ProposalOut:
    """A pending program proposal as the API answers it: each reason with its changes."""
    changes = [(place, entry) for place, (_, entries) in enumerate(firings) for entry in entries]
    return ProposalOut.model_validate(
        {
            "id": 12,
            "kind": "program",
            "program_id": 3,
            "base_version": 4,
            "source": "rules",
            "status": "pending",
            "review_date": "2026-12-13",
            "created_at": "2026-12-13T17:37:05Z",
            "stale": False,
            "changes": [
                {"index": n, "change": entry, "reason": place, "minor": False, "applied": False}
                for n, (place, entry) in enumerate(changes)
            ],
            "reasons": [{"atomic": False, **reason} for reason, _ in firings],
            "exercises": [named(lift.id, lift.name) for lift in LIBRARY.values()],
            **fields,
        }
    )


def targets(*changes: tuple[Entry, Entry]) -> ProposalOut:
    """A proposal of targets: each change with its reason."""
    return answered(
        *((reason, [change]) for change, reason in changes),
        kind="nutrition",
        program_id=None,
        base_version=None,
        exercises=[],
    )


def message(
    proposal: ProposalOut,
    lang: BotLang = "en",
    tone: BotTone = "neutral",
    *,
    url: str = "",
    explain: bool = False,
) -> Reply:
    return proposal_message(proposal, Messages(PACKS[tone, lang]), url, explain=explain)


def body(proposal: ProposalOut, lang: BotLang = "en") -> str:
    """Without the title and the last line."""
    title, _, rest = message(proposal, lang).text.partition("\n\n")
    assert title == TITLES["neutral", lang]
    middle, _, footer = rest.rpartition("\n\n")
    assert footer == FOOTERS["neutral", lang]
    return middle


def dose(kind: str, before: Any, after: Any, exercise_id: int = BENCH, day: int = 0) -> Entry:
    return {
        "type": kind,
        "day_index": day,
        "position": 1,
        "exercise_id": exercise_id,
        "before": before,
        "after": after,
    }


def sets(before: int, after: int, exercise_id: int = BENCH, day: int = 0) -> Entry:
    return dose("sets_changed", before, after, exercise_id, day)


def load(before: float | None, after: float | None, exercise_id: int = BENCH) -> Entry:
    return dose("weight_changed", before, after, exercise_id)


def reps(before: tuple[int, int], after: tuple[int, int], exercise_id: int = BENCH) -> Entry:
    low, high = ({"rep_min": x[0], "rep_max": x[1]} for x in (before, after))
    return dose("reps_changed", low, high, exercise_id)


def planned(exercise_id: int, sets: int, rep_min: int, rep_max: int) -> Entry:
    return {
        "exercise_id": exercise_id,
        "sets": sets,
        "rep_min": rep_min,
        "rep_max": rep_max,
        "rest_seconds": 90,
        "start_weight_kg": None,
        "progression": "double",
    }


def day(name: str, *exercises: Entry) -> Entry:
    return {"name": name, "weekday": None, "start_time": None, "exercises": list(exercises)}


TITLES: dict[tuple[BotTone, BotLang], str] = {
    ("neutral", "en"): "Weekly review: proposed changes to your program",
    ("neutral", "tr"): "Haftalık değerlendirme: programın için önerilen değişiklikler",
    ("hardcore", "en"): "Weekly review. Here's what I'd change in your program",
    ("hardcore", "tr"): "Haftalık değerlendirme. Programında şunları değiştirirdim",
}
FOOTERS: dict[tuple[BotTone, BotLang], str] = {
    ("neutral", "en"): "Nothing changes until you approve. Approving applies all of it.",
    ("neutral", "tr"): "Sen onaylayana kadar hiçbir şey değişmez. Onaylarsan hepsi birden "
    "uygulanır.",
    ("hardcore", "en"): "Nothing moves until you approve. Approving applies all of it.",
    ("hardcore", "tr"): "Sen onaylamadan hiçbir şey değişmez. Onaylarsan hepsi birden uygulanır.",
}
STALLED: Entry = {
    "rule": "stalled_lift",
    "exercise_id": BENCH,
    "weight_kg": 80,
    "reps": [[6, 6, 5, 5], [6, 5, 5, 5], [6, 6, 5, 4]],
    "action": "reps",
    "to_kg": 68.75,
}
DELOAD: Entry = {
    "rule": "deload",
    "exercise_id": SQUAT,
    "trigger": "missed_rep_min",
    "rep_min": 5,
    "reps": [[6, 4, 4], [5, 4, 3]],
    "e1rm_kg": [132, 128.33],
    "average_rpe": 9.5,
    "from_kg": 110,
    "to_kg": 98.75,
}
PAST: Entry = {
    "rule": "overperformance",
    "exercise_id": ROW,
    "rep_max": 12,
    "reps": [[14, 15, 14], [16, 14, 14]],
    "from_kg": 72.5,
    "to_kg": 77.5,
}
LOW: Entry = {
    "rule": "low_adherence",
    "atomic": True,
    "weeks": [
        {"week_start": "2026-11-30", "planned": 4, "done": 2},
        {"week_start": "2026-12-07", "planned": 3, "done": 1},
    ],
    "action": "fewer_days",
    "days_per_week": 5,
}
# The trend and the goal for the scale are numbers no other text holds.
VOLUME_CUT: Entry = {
    "rule": "goal_volume_cut",
    "goal_id": 7,
    "trend_kg": 81.3,
    "target_kg": 74.2,
    "strength_change_pct": -5.9,
}
SWITCH: Entry = {"rule": "template_switch", "goal_id": 8, "exercise_id": SQUAT}
BALANCE: Entry = {"rule": "volume_rebalance", "muscle": "calves", "weekly_sets": 3, "bound": 6}
DRAFT: Entry = {
    "rule": "llm_draft",
    "atomic": True,
    "exercise_id": ROW,
    "muscle": "back",
    "weekly_sets_before": 12,
    "weekly_sets_after": 13,
}
DELOAD_END: Entry = {"rule": "deload_end", "exercise_id": SQUAT, "proposal_id": 9}

# The start weight the program holds is 61.5 kg: no line shows it where the reason knows the load
# that was lifted last.
REASONS: dict[str, tuple[Entry, list[Entry], str, str]] = {
    "stalled, another range": (
        STALLED,
        [sets(4, 3), reps((5, 8), (8, 11)), load(61.5, 68.75)],
        "Three full sessions with the same top load, in which neither the best set nor the total "
        "reps of the planned sets grew. A higher rep range gives a new way forward:\n"
        "• Bench Press, day 1: sets 4 → 3 · reps 5-8 → 8-11 · load 80 kg → 68.75 kg "
        "(up to 80 kg: 6, 6, 5, 5 · 6, 5, 5, 5 · 6, 6, 5, 4)",
        "En ağır yükü aynı olan üç tam antrenmanda ne bu yükle bir sette yapılan en çok tekrar ne "
        "de planlanan setlerin toplam tekrarı arttı. Daha yüksek bir tekrar aralığı yeni bir yol "
        "açar:\n"
        "• Bench Press, 1. gün: set 4 → 3 · tekrar 5-8 → 8-11 · yük 80 kg → 68.75 kg "
        "(en çok 80 kg: 6, 6, 5, 5 · 6, 5, 5, 5 · 6, 6, 5, 4)",
    ),
    "stalled, another exercise": (
        {**STALLED, "action": "swap", "to_kg": None},
        [
            {
                "type": "exercise_swapped",
                "day_index": 1,
                "position": 0,
                "before": planned(BENCH, 4, 5, 8),
                "after": planned(DUMBBELL_BENCH, 3, 6, 9),
            }
        ],
        "Three full sessions with the same top load, in which neither the best set nor the total "
        "reps of the planned sets grew. Another exercise for the same muscle takes over:\n"
        "• Day 2: Bench Press → Dumbbell Bench Press, 3 x 6-9 "
        "(up to 80 kg: 6, 6, 5, 5 · 6, 5, 5, 5 · 6, 6, 5, 4)",
        "En ağır yükü aynı olan üç tam antrenmanda ne bu yükle bir sette yapılan en çok tekrar ne "
        "de planlanan setlerin toplam tekrarı arttı. Yerine aynı kas için başka bir egzersiz "
        "geliyor:\n"
        "• 2. gün: Bench Press → Dumbbell Bench Press, 3 x 6-9 "
        "(en çok 80 kg: 6, 6, 5, 5 · 6, 5, 5, 5 · 6, 6, 5, 4)",
    ),
    "deload, rated hard": (
        {**DELOAD, "trigger": "rpe"},
        [sets(3, 2, SQUAT), load(61.5, 98.75, SQUAT)],
        "The estimated 1RM fell over two sessions, and the sets you rated in them were very hard "
        "on average. Lighter for a while, so that recovery catches up:\n"
        "• Back Squat, day 1: sets 3 → 2 · load 110 kg → 98.75 kg "
        "(1RM 132 kg → 128.33 kg, RPE 9.5)",
        "İki antrenmanda tahmini 1RM düştü ve bunlarda puanladığın setler ortalamada çok zordu. "
        "Toparlanman yetişsin diye bir süre daha hafif:\n"
        "• Back Squat, 1. gün: set 3 → 2 · yük 110 kg → 98.75 kg "
        "(1RM 132 kg → 128.33 kg, RPE 9.5)",
    ),
    "deload, missed reps": (
        DELOAD,
        [sets(3, 2, SQUAT), load(61.5, 98.75, SQUAT)],
        "Each of the last two sessions had a set under the planned reps. Lighter for a while, so "
        "that they are in reach again:\n"
        "• Back Squat, day 1: sets 3 → 2 · load 110 kg → 98.75 kg "
        "(at least 5 planned: 6, 4, 4 · 5, 4, 3)",
        "Son iki antrenmanın ikisinde de planlanan tekrarın altında kalan set var. Yeniden "
        "ulaşılır olsun diye bir süre daha hafif:\n"
        "• Back Squat, 1. gün: set 3 → 2 · yük 110 kg → 98.75 kg "
        "(planda en az 5: 6, 4, 4 · 5, 4, 3)",
    ),
    "the end of a deload": (
        DELOAD_END,
        [sets(2, 3, SQUAT, day=2)],
        "Trained since it was made lighter. The set it lost comes back:\n"
        "• Back Squat, day 3: sets 2 → 3",
        "Hafifletildikten sonra çalışıldı. Eksilen set geri geliyor:\n"
        "• Back Squat, 3. gün: set 2 → 3",
    ),
    "past the plan": (
        PAST,
        [load(61.5, 77.5, ROW)],
        "In the last two sessions every set went at least 2 reps past the plan. A bigger step up "
        "than usual:\n"
        "• Barbell Row, day 1: load 72.5 kg → 77.5 kg (up to 12 planned: 14, 15, 14 · 16, 14, 14)",
        "Son iki antrenmanda her set planı en az 2 tekrar geçti. Her zamankinden büyük bir "
        "artış:\n"
        "• Barbell Row, 1. gün: yük 72.5 kg → 77.5 kg (planda en çok 12: 14, 15, 14 · 16, 14, 14)",
    ),
    "few days, a day less": (
        LOW,
        [{"type": "day_removed", "day_index": 4, "day": day("Upper C", planned(BENCH, 3, 5, 8))}],
        "Planned days trained in the last two weeks: 2/4, 1/3. The program is made again with 4 "
        "days a week instead of 5, so that it fits your week:\n"
        "• Day 5: the day goes, Upper C",
        "Son iki haftada yapılan planlı günler: 2/4, 1/3. Program, haftana uysun diye 5 yerine "
        "haftada 4 günle yeniden kuruluyor:\n"
        "• 5. gün: gün kalkıyor, Upper C",
    ),
    "few days, shorter ones": (
        {**LOW, "action": "shorter_sessions"},
        [sets(3, 2, CURL)],
        "Planned days trained in the last two weeks: 2/4, 1/3. The days stay, with less to do in "
        "them, so that they fit your week:\n"
        "• Dumbbell Curl, day 1: sets 3 → 2",
        "Son iki haftada yapılan planlı günler: 2/4, 1/3. Günler kalıyor; haftana uysun diye "
        "içlerinde daha az iş var:\n"
        "• Dumbbell Curl, 1. gün: set 3 → 2",
    ),
    "a volume cut": (
        VOLUME_CUT,
        [sets(4, 3, SQUAT)],
        "The estimated 1RM of your main lifts fell by 5.9% (median) within four weeks, while your "
        "goal for the scale is below your trend. These exercises get one set less, so that "
        "recovery catches up:\n"
        "• Back Squat, day 1: sets 4 → 3",
        "Ana kaldırışlarında tahmini 1RM dört hafta içinde %5.9 (medyan) düştü; tartı hedefin de "
        "eğiliminin altında. Toparlanman yetişsin diye şu egzersizlerden bir set eksiliyor:\n"
        "• Back Squat, 1. gün: set 4 → 3",
    ),
    "a strength goal": (
        SWITCH,
        [{"type": "goal_changed", "before": "hypertrophy", "after": "strength"}],
        "You set a strength goal for Back Squat, and the program is built for muscle growth. It "
        "becomes a strength program, with the sets, reps and rest for it:\n"
        "• Goal: muscle growth → strength",
        "Back Squat için kuvvet hedefi koydun, program ise kas gelişimi için kurulu. Kuvvet "
        "programına dönüşüyor; set, tekrar ve dinlenme değerleri buna göre:\n"
        "• Amaç: kas gelişimi → kuvvet",
    ),
    "few sets for a muscle": (
        BALANCE,
        [sets(3, 4, CALF)],
        "Under the 6 planned sets a week that the app plans for a muscle at least. One set more:\n"
        "• Dumbbell Calf Raise, day 1: sets 3 → 4 (Calves: 3 sets a week)",
        "Uygulamanın bir kas için en az planladığı haftalık 6 setin altında. Bir set ekleniyor:\n"
        "• Dumbbell Calf Raise, 1. gün: set 3 → 4 (Baldır: haftada 3 set)",
    ),
    "many sets for a muscle": (
        {**BALANCE, "weekly_sets": 27, "bound": 24},
        [sets(5, 4, CALF)],
        "Above the 24 planned sets a week that the app plans for a muscle at most. One set less:\n"
        "• Dumbbell Calf Raise, day 1: sets 5 → 4 (Calves: 27 sets a week)",
        "Uygulamanın bir kas için en çok planladığı haftalık 24 setin üstünde. Bir set "
        "eksiliyor:\n"
        "• Dumbbell Calf Raise, 1. gün: set 5 → 4 (Baldır: haftada 27 set)",
    ),
    "a draft": (
        DRAFT,
        [sets(3, 4, ROW)],
        "From the changes you asked for. An AI model drafted them, and the rules of the app let "
        "them stand:\n"
        "• Barbell Row, day 1: sets 3 → 4 (Back: 12 → 13 sets a week)",
        "İstediğin değişikliklerden. Bir yapay zekâ modeli hazırladı, uygulamanın kurallarından "
        "geçti:\n"
        "• Barbell Row, 1. gün: set 3 → 4 (Sırt: haftada 12 → 13 set)",
    ),
}
DAY = {"day_index": 1}
AT = {"day_index": 1, "position": 2}
# Under a reason without brackets, each kind alone.
CHANGES: dict[str, tuple[Entry, str, str]] = {
    "sets": (sets(3, 4), "Bench Press, day 1: sets 3 → 4", "Bench Press, 1. gün: set 3 → 4"),
    "reps": (
        reps((5, 5), (6, 10)),
        "Bench Press, day 1: reps 5 → 6-10",
        "Bench Press, 1. gün: tekrar 5 → 6-10",
    ),
    "rest": (
        dose("rest_changed", 90, 120),
        "Bench Press, day 1: rest 90 → 120 s",
        "Bench Press, 1. gün: dinlenme 90 → 120 sn",
    ),
    "a start weight": (
        load(60, 62.5),
        "Bench Press, day 1: load 60 kg → 62.5 kg",
        "Bench Press, 1. gün: yük 60 kg → 62.5 kg",
    ),
    "a first start weight": (
        load(None, 62.5),
        "Bench Press, day 1: load 62.5 kg",
        "Bench Press, 1. gün: yük 62.5 kg",
    ),
    "no start weight any more": (
        load(60, None),
        "Bench Press, day 1: no start load",
        "Bench Press, 1. gün: başlangıç yükü yok",
    ),
    "the progression": (
        dose("progression_changed", "double", "none"),
        "Bench Press, day 1: the other kind of progression",
        "Bench Press, 1. gün: öteki ilerleme türü",
    ),
    "a swap": (
        {
            "type": "exercise_swapped",
            **AT,
            "before": planned(BENCH, 4, 5, 8),
            "after": planned(DUMBBELL_BENCH, 3, 6, 6),
        },
        "Day 2: Bench Press → Dumbbell Bench Press, 3 x 6",
        "2. gün: Bench Press → Dumbbell Bench Press, 3 x 6",
    ),
    "an exercise more": (
        {"type": "exercise_added", **AT, "exercise": planned(CURL, 3, 8, 12)},
        "Day 2: new: Dumbbell Curl, 3 x 8-12",
        "2. gün: yeni: Dumbbell Curl, 3 x 8-12",
    ),
    "an exercise less": (
        {"type": "exercise_removed", **AT, "exercise": planned(CURL, 3, 8, 12)},
        "Day 2: out: Dumbbell Curl",
        "2. gün: çıkıyor: Dumbbell Curl",
    ),
    "the order": (
        {"type": "exercises_reordered", **DAY, "before": [BENCH, ROW], "after": [ROW, BENCH]},
        "Day 2: another order of the exercises",
        "2. gün: egzersizlerin sırası değişiyor",
    ),
    "a day more": (
        {
            "type": "day_added",
            **DAY,
            "day": day("Legs", planned(SQUAT, 3, 5, 8), planned(CALF, 3, 8, 12)),
        },
        "Day 2: new day, Legs, exercises: 2",
        "2. gün: yeni gün, Legs, egzersiz: 2",
    ),
    "a day less": (
        {"type": "day_removed", **DAY, "day": day("Legs", planned(SQUAT, 3, 5, 8))},
        "Day 2: the day goes, Legs",
        "2. gün: gün kalkıyor, Legs",
    ),
    "a day's name": (
        {"type": "day_renamed", **DAY, "before": "Upper A", "after": "Push"},
        "Day 2: Upper A → Push",
        "2. gün: Upper A → Push",
    ),
    "a day's time": (
        {
            "type": "day_rescheduled",
            **DAY,
            "before": {"weekday": 0, "start_time": "18:00:00"},
            "after": {"weekday": 1, "start_time": "18:00:00"},
        },
        "Day 2: another weekday or start time",
        "2. gün: haftanın günü ya da başlama saati değişiyor",
    ),
    "the program's name": (
        {"type": "program_renamed", "before": "Old", "after": "New"},
        "Name: Old → New",
        "Ad: Old → New",
    ),
    "the goal": (
        {"type": "goal_changed", "before": "general", "after": "hypertrophy"},
        "Goal: general fitness → muscle growth",
        "Amaç: genel kondisyon → kas gelişimi",
    ),
    "the weeks": (
        {"type": "weeks_changed", "before": 8, "after": 12},
        "Weeks: 8 → 12",
        "Hafta: 8 → 12",
    ),
}


# ---------------------------------------------------------------- word for word


@languages
@pytest.mark.parametrize("form", list(REASONS))
def test_each_form_of_a_reason(form: str, lang: BotLang) -> None:
    reason, entries, english, turkish = REASONS[form]
    assert body(answered((reason, entries)), lang) == {"en": english, "tr": turkish}[lang]


@languages
@pytest.mark.parametrize("kind", list(CHANGES))
def test_each_kind_of_change(kind: str, lang: BotLang) -> None:
    entry, english, turkish = CHANGES[kind]
    *_, line = body(answered((DELOAD_END, [entry])), lang).split("\n")
    assert line == {"en": f"• {english}", "tr": f"• {turkish}"}[lang]


def test_no_rule_and_no_kind_of_change_is_left_out_above() -> None:
    def names(union: Any, field: str) -> set[str]:
        models = get_args(get_args(union)[0])
        return {get_args(model.model_fields[field].annotation)[0] for model in models}

    assert {reason["rule"] for reason, *_ in REASONS.values()} == names(Reason, "rule")
    assert {entry["type"] for entry, *_ in CHANGES.values()} == names(DiffEntry, "type")


MUSCLES = {
    "chest": ("Chest", "Göğüs"),
    "back": ("Back", "Sırt"),
    "shoulders": ("Shoulders", "Omuz"),
    "biceps": ("Biceps", "Pazı"),
    "triceps": ("Triceps", "Arka kol"),
    "forearms": ("Forearms", "Ön kol"),
    "quads": ("Quads", "Ön bacak"),
    "hamstrings": ("Hamstrings", "Arka bacak"),
    "glutes": ("Glutes", "Kalça"),
    "calves": ("Calves", "Baldır"),
    "core": ("Core", "Karın"),
}


@pytest.mark.parametrize("muscle", list(Muscle))
def test_each_muscle_has_its_name(muscle: Muscle) -> None:
    proposal = answered(({**BALANCE, "muscle": muscle.value}, [sets(3, 4, CALF)]))
    english, turkish = MUSCLES[muscle.value]
    assert body(proposal, "en").endswith(f"({english}: 3 sets a week)")
    assert body(proposal, "tr").endswith(f"({turkish}: haftada 3 set)")


@pytest.mark.parametrize(
    ("goal", "english", "turkish"),
    [
        (ProgramGoal.STRENGTH, "strength", "kuvvet"),
        (ProgramGoal.HYPERTROPHY, "muscle growth", "kas gelişimi"),
        (ProgramGoal.GENERAL, "general fitness", "genel kondisyon"),
    ],
)
def test_each_goal_has_its_name(goal: ProgramGoal, english: str, turkish: str) -> None:
    entry = {"type": "goal_changed", "before": goal, "after": "strength"}
    proposal = answered((DELOAD_END, [entry]))
    assert f"• Goal: {english} → " in body(proposal, "en")
    assert f"• Amaç: {turkish} → " in body(proposal, "tr")


FOUR_REASONS = (
    (
        {**DELOAD, "reps": [[5, 4, 4], [4, 4, 3]]},
        [sets(3, 2, SQUAT, day=1), {**load(100, 98.75, SQUAT), "day_index": 1}],
    ),
    (
        {**STALLED, "reps": [[6, 6, 5, 5], [6, 6, 5, 5], [6, 5, 5, 5]]},
        [sets(4, 3), reps((5, 8), (8, 11)), load(60, 68.75)],
    ),
    (PAST, [load(60, 77.5, ROW)]),
    (BALANCE, [sets(3, 4, CALF)]),
)


def test_a_whole_message_with_the_explanation_switched_on() -> None:
    reply = message(answered(*FOUR_REASONS), url=f"{WEB}/", explain=True)
    assert reply.text == (
        """\
Weekly review: proposed changes to your program

Each of the last two sessions had a set under the planned reps. Lighter for a while, so that they \
are in reach again:
• Back Squat, day 2: sets 3 → 2 · load 110 kg → 98.75 kg (at least 5 planned: 5, 4, 4 · 4, 4, 3)

Three full sessions with the same top load, in which neither the best set nor the total reps of \
the planned sets grew. A higher rep range gives a new way forward:
• Bench Press, day 1: sets 4 → 3 · reps 5-8 → 8-11 · load 80 kg → 68.75 kg \
(up to 80 kg: 6, 6, 5, 5 · 6, 6, 5, 5 · 6, 5, 5, 5)

In the last two sessions every set went at least 2 reps past the plan. A bigger step up than usual:
• Barbell Row, day 1: load 72.5 kg → 77.5 kg (up to 12 planned: 14, 15, 14 · 16, 14, 14)

Under the 6 planned sets a week that the app plans for a muscle at least. One set more:
• Dumbbell Calf Raise, day 1: sets 3 → 4 (Calves: 3 sets a week)

Nothing changes until you approve. Approving applies all of it.

Explain sends the reasons and the numbers of this proposal to Anthropic, an AI provider, with the \
exercises it names and the loads you lifted, where there are any. Your scale readings and your \
goal for the scale are not sent."""
    )
    assert reply.keyboard == (
        (Button("✅ Approve", "pr:12:a"), Button("❌ Reject", "pr:12:r")),
        (LinkButton("✏️ Review on web", "https://dash.example/proposals"),),
        (Button("💬 Explain (AI)", "pr:12:e"),),
    )


def test_the_same_message_in_the_hardcore_turkish_pack() -> None:
    reply = message(answered(*FOUR_REASONS), "tr", "hardcore", url=WEB)
    assert reply.text == (
        """\
Haftalık değerlendirme. Programında şunları değiştirirdim

Son iki antrenmanın ikisinde de planlanan tekrarın altında kalan set var. Yeniden ulaşılır olsun \
diye bir süre daha hafif:
• Back Squat, 2. gün: set 3 → 2 · yük 110 kg → 98.75 kg (planda en az 5: 5, 4, 4 · 4, 4, 3)

En ağır yükü aynı olan üç tam antrenmanda ne bu yükle bir sette yapılan en çok tekrar ne de \
planlanan setlerin toplam tekrarı arttı. Daha yüksek bir tekrar aralığı yeni bir yol açar:
• Bench Press, 1. gün: set 4 → 3 · tekrar 5-8 → 8-11 · yük 80 kg → 68.75 kg \
(en çok 80 kg: 6, 6, 5, 5 · 6, 6, 5, 5 · 6, 5, 5, 5)

Son iki antrenmanda her set planı en az 2 tekrar geçti. Her zamankinden büyük bir artış:
• Barbell Row, 1. gün: yük 72.5 kg → 77.5 kg (planda en çok 12: 14, 15, 14 · 16, 14, 14)

Uygulamanın bir kas için en az planladığı haftalık 6 setin altında. Bir set ekleniyor:
• Dumbbell Calf Raise, 1. gün: set 3 → 4 (Baldır: haftada 3 set)

Sen onaylamadan hiçbir şey değişmez. Onaylarsan hepsi birden uygulanır."""
    )
    assert reply.keyboard == (
        (Button("✅ Onayla", "pr:12:a"), Button("❌ Reddet", "pr:12:r")),
        (LinkButton("✏️ Web'de incele", "https://dash.example/proposals"),),
    )


# ---------------------------------------------------------------- the form of a program's message


def test_reasons_with_the_same_sentence_stand_under_one() -> None:
    """In the order the sentences come up, also when another one stands between them."""
    other = {**STALLED, "exercise_id": SQUAT, "weight_kg": 100}
    proposal = answered(
        (STALLED, [reps((5, 8), (8, 11))]),
        (PAST, [load(60, 77.5, ROW)]),
        (other, [reps((3, 5), (6, 8), SQUAT)]),
    )
    assert [line[:24] for line in body(proposal).split("\n")] == [
        "Three full sessions with",
        "• Bench Press, day 1: re",
        "• Back Squat, day 1: rep",
        "",
        "In the last two sessions",
        "• Barbell Row, day 1: lo",
    ]


def test_brackets_stand_behind_the_first_line_of_their_reason() -> None:
    proposal = answered(
        (BALANCE, [sets(3, 4, CALF), sets(2, 3, CALF, day=1)]), (BALANCE, [sets(5, 6, CURL)])
    )
    assert body(proposal).split("\n")[1:] == [
        "• Dumbbell Calf Raise, day 1: sets 3 → 4 (Calves: 3 sets a week)",
        "• Dumbbell Calf Raise, day 2: sets 2 → 3",
        "• Dumbbell Curl, day 1: sets 5 → 6 (Calves: 3 sets a week)",
    ]


def lines_and_rest(proposal: ProposalOut) -> tuple[int, str]:
    """How many lines the sentences and places take, and what stands after them."""
    shown, _, rest = body(proposal).partition("\n\n… ")
    return sum(bool(line) for line in shown.split("\n")), rest


def test_sixteen_lines_and_then_the_count_of_the_changes_left() -> None:
    """Fifteen places with three changes each fill the room; two more places are six changes."""
    places = [
        (
            {**DELOAD_END, "exercise_id": number},
            [
                {**entry, "exercise_id": number}
                for entry in (sets(3, 2), reps((5, 8), (8, 11)), load(60, 70))
            ],
        )
        for number in range(1, 18)
    ]
    assert lines_and_rest(answered(*places[:15])) == (16, "")
    assert lines_and_rest(answered(*places)) == (16, "and more changes: 6")
    turkish = body(answered(*places), "tr")
    assert turkish.endswith("\n\n… ve 6 değişiklik daha")


def test_a_sentence_is_not_shown_without_a_place_under_it() -> None:
    """With one line of room left the next sentence would stand alone."""
    places = [({**DELOAD_END, "exercise_id": n}, [sets(3, 4, n)]) for n in range(1, 15)]
    proposal = answered(*places, (BALANCE, [sets(3, 4, CALF)]))
    assert "Calf" not in body(proposal)
    assert lines_and_rest(proposal) == (15, "and more changes: 1")
    shorter = answered(*places[1:], (BALANCE, [sets(3, 4, CALF)]))
    assert lines_and_rest(shorter) == (16, "")


def test_long_names_are_cut_at_forty_characters() -> None:
    forty, longer = "n" * 40, "m" * 41
    exercises = [named(BENCH, forty), named(ROW, longer), named(SQUAT, longer)]
    entries = [
        sets(3, 4),
        sets(3, 4, ROW),
        {"type": "day_renamed", "day_index": 0, "before": longer, "after": forty},
        {"type": "day_removed", "day_index": 1, "day": day(longer, planned(SQUAT, 3, 5, 8))},
        {"type": "day_added", "day_index": 1, "day": day(longer, planned(SQUAT, 3, 5, 8))},
        {"type": "program_renamed", "before": forty, "after": longer},
    ]
    cut = f"{'m' * 39}…"
    assert body(answered((DELOAD_END, entries), exercises=exercises)).split("\n")[1:] == [
        f"• {forty}, day 1: sets 3 → 4",
        f"• {cut}, day 1: sets 3 → 4",
        f"• Day 1: {cut} → {forty}",
        f"• Day 2: the day goes, {cut}",
        f"• Day 2: new day, {cut}, exercises: 1",
        f"• Name: {forty} → {cut}",
    ]
    assert f"a strength goal for {cut}," in body(
        answered((SWITCH, [sets(3, 4)]), exercises=exercises)
    )


def test_brackets_are_cut_at_sixty_characters_and_never_inside_a_number() -> None:
    """`12` cut in two would read as one rep."""

    def saw(*sessions: list[int], kg: float = 80) -> str:
        reason = {**STALLED, "weight_kg": kg, "reps": sessions}
        line = body(answered((reason, [sets(4, 3)]))).split("\n")[1]
        return line.partition(" (")[2].removesuffix(")")

    fits = saw([12] * 5, [12] * 5, [12, 1])
    assert fits == "up to 80 kg: 12, 12, 12, 12, 12 · 12, 12, 12, 12, 12 · 12, 1"
    assert len(fits) == 60
    cut = saw([12] * 5, [12] * 5, [12, 12])
    assert cut == "up to 80 kg: 12, 12, 12, 12, 12 · 12, 12, 12, 12, 12 · 12, …"
    # The sixtieth character is the 2 of a 12.
    cut = saw([12] * 5, [12] * 5, [12, 12], kg=102.5)
    assert cut == "up to 102.5 kg: 12, 12, 12, 12, 12 · 12, 12, 12, 12, 12 · …"


def test_the_load_before_is_the_one_last_lifted() -> None:
    """The start weight of the program, 61.5 kg, can be months old (ADR 0018)."""
    for reason, lifted in ((STALLED, "80 kg"), (DELOAD, "110 kg"), (PAST, "72.5 kg")):
        assert f"load {lifted} → 50 kg" in body(answered((reason, [load(61.5, 50)])))
    draft = {**DRAFT, "from_kg": 45}
    assert "load 45 kg → 50 kg" in body(answered((draft, [load(61.5, 50)])))
    # One that is the same is no change of the load.
    assert "day 1: load 80 kg (up to" in body(answered((STALLED, [load(61.5, 80)])))


@pytest.mark.parametrize("explain", [True, False])
def test_a_volume_cut_names_the_goal_without_its_weights(explain: bool) -> None:
    proposal = answered((VOLUME_CUT, [sets(4, 3)]))
    for tone, lang in PACKS:
        text = message(proposal, lang, tone, explain=explain).text
        assert not any(number in text for number in ("81.3", "81,3", "74.2", "74,2", " kg"))


def test_an_exercise_that_is_gone_does_not_stop_the_message() -> None:
    proposal = answered((SWITCH, [sets(4, 3)]), exercises=[])
    assert "a strength goal for ?," in body(proposal)
    assert "• ?, day 1: sets 4 → 3" in body(proposal)


# ---------------------------------------------------------------- the title, the last line


@every_pack
def test_the_title_and_the_last_line_follow_the_tone(tone: BotTone, lang: BotLang) -> None:
    title, *reasons, footer = message(answered(*FOUR_REASONS), lang, tone).text.split("\n\n")
    assert (title, footer) == (TITLES[tone, lang], FOOTERS[tone, lang])
    assert reasons == body(answered(*FOUR_REASONS), lang).split("\n\n")


APPLIED: dict[tuple[BotTone, BotLang], str] = {
    ("neutral", "en"): "Weekly review: small changes made to your program, as your settings say",
    ("neutral", "tr"): "Haftalık değerlendirme: ayarlarında yazdığı gibi programına işlenen küçük "
    "değişiklikler",
    ("hardcore", "en"): "Weekly review. Small stuff, already in your program, as your settings say",
    ("hardcore", "tr"): "Haftalık değerlendirme. Ufak işler; ayarlarında yazdığı gibi programına "
    "işledim",
}


@every_pack
def test_changes_the_review_applied_are_told_and_not_asked(tone: BotTone, lang: BotLang) -> None:
    """With the same reasons, no last line on approving and nothing to press but the web."""
    firing = (PAST, [load(60, 77.5, ROW)])
    reply = message(answered(firing, status="applied"), lang, tone, url=WEB, explain=True)
    assert reply.text == f"{APPLIED[tone, lang]}\n\n{body(answered(firing), lang)}"
    assert reply.keyboard is not None
    assert [type(button) for row in reply.keyboard for button in row] == [LinkButton]


# ---------------------------------------------------------------- targets

KCAL, PROTEIN = (
    (KCAL_CHANGE_EXAMPLE, ENERGY_REASON_EXAMPLE),
    (PROTEIN_CHANGE_EXAMPLE, PROTEIN_REASON_EXAMPLE),
)
TARGETS_TEXT: dict[BotLang, str] = {
    "en": """\
Weekly review: a proposal for your daily targets
Calories a day: 2400 kcal → 2250 kcal
Protein a day: 120 g → 130 g

The calories are worked out from your food log, your scale readings and the goal you set for the \
scale. You burn an estimated 2522 kcal a day. The proposed target is 2250 kcal a day, 272 kcal \
below that estimate. A target moves by at most 150 kcal at a time, and it was 2400 kcal. When food \
is missing from the log, the estimate is too low, and so is the target.

The proposed protein target is 130 g a day. That is the low end of the range the app uses for \
80 kg, 128 g to 176 g, rounded up.

A target you approve stays as it is when you stop using the scale or logging, or end the goal. \
Keep doing both while you follow it, and set it anew when you stop or reach the goal.

The estimate takes about four weeks to follow a lasting change. If you train much more than \
before, or begin to log everything, you may need to eat more than the target until then.

These numbers are estimates for healthy adults. If you are pregnant or breastfeeding, have or had \
an eating disorder, or have a medical condition, talk to a doctor or a dietitian before you follow \
them.

The protein range is for healthy adults who train. With a kidney disease, one kidney or a raised \
risk of kidney disease, let a doctor or a dietitian set the amount.

Nothing changes until you approve. Approving applies all of it.""",
    "tr": """\
Haftalık değerlendirme: günlük hedeflerin için bir öneri
Günlük kalori: 2400 kcal → 2250 kcal
Günlük protein: 120 g → 130 g

Kaloriler yiyecek kaydından, tartı ölçümlerinden ve tartı için koyduğun hedeften hesaplanır. Günde \
tahminen 2522 kcal yakıyorsun. Önerilen hedef günde 2250 kcal: bu tahminin 272 kcal altında. Bir \
hedef tek seferde en fazla 150 kcal değişir; önceki hedef 2400 kcal idi. Kayıtta eksik yiyecek \
varsa tahmin olduğundan düşük çıkar, hedef de öyle.

Önerilen protein hedefi günde 130 g. Bu, uygulamanın 80 kg için kullandığı 128 g ile 176 g \
aralığının yukarı yuvarlanmış alt ucudur.

Onayladığın hedef, tartılmayı ya da kayıt tutmayı bıraktığında veya hedefi sonlandırdığında olduğu \
gibi kalır. Ona uyduğun sürece ikisini de sürdür; bıraktığında ya da hedefe vardığında onu yeniden \
belirle.

Tahminin kalıcı bir değişikliği yakalaması yaklaşık dört hafta sürer. Eskisinden çok daha fazla \
antrenman yapıyorsan ya da her şeyi kaydetmeye yeni başladıysan, o zamana kadar hedeften daha çok \
yemen gerekebilir.

Bu sayılar sağlıklı yetişkinler için tahminlerdir. Hamileysen, emziriyorsan, yemeyle ilgili bir \
bozukluğun varsa ya da geçmişte olduysa veya bir sağlık sorunun varsa, bunlara uymadan önce bir \
doktorla ya da diyetisyenle konuş.

Protein aralığı, antrenman yapan sağlıklı yetişkinler içindir. Böbrek hastalığın ya da tek \
böbreğin varsa veya böbrek hastalığı riskin yüksekse, miktarı bir doktor ya da diyetisyen \
belirlesin.

Sen onaylayana kadar hiçbir şey değişmez. Onaylarsan hepsi birden uygulanır.""",
}


@every_pack
def test_a_whole_message_on_targets_is_the_same_in_every_tone(tone: BotTone, lang: BotLang) -> None:
    """The example of the brief, word for word: every text stands before the last line, and so
    before the buttons (ADR 0046)."""
    reply = message(targets(KCAL, PROTEIN), lang, tone, url=WEB, explain=True)
    assert reply.text == TARGETS_TEXT[lang]
    assert reply.keyboard is not None
    assert [len(row) for row in reply.keyboard] == [2, 1]


ALWAYS = {NeutralKey.TARGET_STAYS, NeutralKey.TARGETS_FOOTER}
WITH_CALORIES = {
    NeutralKey.TARGET_LAG,
    NeutralKey.TARGET_HEALTH_CALORIES,
    NeutralKey.TARGET_LOG_GAPS,
}
WITH_PROTEIN = {NeutralKey.TARGET_HEALTH_PROTEIN}


@languages
@pytest.mark.parametrize(
    ("change", "said"),
    [
        pytest.param(KCAL, ALWAYS | WITH_CALORIES, id="calories"),
        pytest.param(PROTEIN, ALWAYS | WITH_PROTEIN, id="protein"),
    ],
)
def test_each_target_has_the_sentences_that_belong_to_it(
    change: tuple[Entry, Entry], said: set[NeutralKey], lang: BotLang
) -> None:
    text = message(targets(change), lang).text
    keys = ALWAYS | WITH_CALORIES | WITH_PROTEIN
    assert {key for key in keys if NEUTRAL_TEXTS[lang][key] in text} == said
    assert text.endswith(NEUTRAL_TEXTS[lang][NeutralKey.TARGETS_FOOTER])


@pytest.mark.parametrize(
    ("lang", "kcal", "protein"),
    [
        ("en", "Calories a day: 2250 kcal (none is set)", "Protein a day: 130 g (none is set)"),
        (
            "tr",
            "Günlük kalori: 2250 kcal (şu an hedef yok)",
            "Günlük protein: 130 g (şu an hedef yok)",
        ),
    ],
)
def test_a_first_target_says_that_none_is_set(lang: BotLang, kcal: str, protein: str) -> None:
    def first(change: tuple[Entry, Entry]) -> tuple[Entry, Entry]:
        return {**change[0], "before": None}, change[1]

    _, *lines = (
        message(targets(first(KCAL), first(PROTEIN)), lang).text.split("\n\n")[0].split("\n")
    )
    assert lines == [kcal, protein]


def test_what_the_goal_alone_asks_for_is_shown_nowhere() -> None:
    """`aimed_kcal` can lie below a limit that the target keeps (ADR 0046)."""
    aimed = (KCAL_CHANGE_EXAMPLE, {**ENERGY_REASON_EXAMPLE, "aimed_kcal": 1987.3})
    for tone, lang in PACKS:
        text = message(targets(aimed), lang, tone).text
        assert "198" not in text


# ---------------------------------------------------------------- buttons and openers


def actions(reply: Reply) -> list[str]:
    """Each button by what it does."""
    return [
        "link" if isinstance(button, LinkButton) else button.data.rpartition(":")[2]
        for row in reply.keyboard or ()
        for button in row
    ]


@pytest.mark.parametrize(
    ("url", "link"),
    [
        (WEB, "https://dash.example/proposals"),
        ("https://dash.example/app/", "https://dash.example/app/proposals"),
        # Telegram can refuse a whole message for one button.
        ("http://localhost:3000", None),
        ("", None),
    ],
)
def test_the_web_button_needs_an_https_address(url: str, link: str | None) -> None:
    for proposal in (answered((PAST, [sets(3, 4)])), targets(KCAL)):
        reply = message(proposal, url=url)
        links = [b.url for row in reply.keyboard or () for b in row if isinstance(b, LinkButton)]
        assert links == ([] if link is None else [link])
        assert actions(reply) == ["a", "r"] + ["link"] * (link is not None)


def test_the_notice_in_turkish_stands_below_the_last_line() -> None:
    reply = message(answered((PAST, [sets(3, 4)])), "tr", explain=True)
    footer = FOOTERS["neutral", "tr"]
    assert reply.text.endswith(
        f"\n\n{footer}\n\nAçıkla'ya dokunursan bu önerinin gerekçeleri ve sayıları, varsa adı "
        "geçen egzersizler ve kaldırdığın yükler de dahil, bir yapay zekâ sağlayıcısı olan "
        "Anthropic'e gönderilir. Tartı ölçümlerin ve tartı hedefin gönderilmez."
    )
    assert reply.keyboard is not None
    assert reply.keyboard[-1] == (Button("💬 Açıkla (yapay zekâ)", "pr:12:e"),)


def test_the_explanation_has_a_button_and_a_notice_only_where_it_is_asked_for() -> None:
    notice = NEUTRAL_TEXTS["en"][NeutralKey.EXPLAIN_NOTICE]
    program, food = answered((PAST, [sets(3, 4)])), targets(KCAL, PROTEIN)
    applied = answered((PAST, [sets(3, 4)]), status="applied")
    shown = {
        name: (actions(reply), notice in reply.text)
        for name, reply in {
            "on": message(program, explain=True),
            "off": message(program),
            "applied": message(applied, explain=True),
            "targets": message(food, explain=True),
        }.items()
    }
    assert shown == {
        "on": (["a", "r", "e"], True),
        "off": (["a", "r"], False),
        "applied": ([], False),
        "targets": (["a", "r"], False),
    }
    assert message(applied).keyboard is None


def test_the_callback_data_of_the_largest_id_fits() -> None:
    reply = message(answered((PAST, [sets(3, 4)]), id=2**63 - 1), url=WEB, explain=True)
    data = [b.data for row in reply.keyboard or () for b in row if isinstance(b, Button)]
    assert data == [f"pr:9223372036854775807:{action}" for action in "are"]
    assert all(len(entry.encode()) <= MAX_CALLBACK_DATA for entry in data)


@pytest.mark.parametrize("form", list(REASONS))
def test_no_opener_above_what_follows_from_few_days_or_a_goal_for_the_scale(form: str) -> None:
    """ADR 0048: two weeks of few sessions can be two weeks of illness."""
    reason, entries, *_ = REASONS[form]
    calm = reason["rule"] in {"low_adherence", "goal_volume_cut"}
    assert message(answered((reason, entries))).plain is calm
    # Also beside a reason that is not calm.
    assert message(answered((PAST, [load(60, 77.5, ROW)]), (reason, entries))).plain is calm


def test_no_opener_above_targets() -> None:
    for change in (KCAL, PROTEIN):
        assert message(targets(change)).plain


# ---------------------------------------------------------------- the longest message


def units(text: str) -> int:
    """UTF-16 code units: the strictest way to count Telegram's characters."""
    return len(text.encode("utf-16-le")) // 2


@every_pack
def test_the_largest_program_fits_a_message(tone: BotTone, lang: BotLang) -> None:
    """Every place stalled, with names of 80 characters outside Unicode's first plane and the most
    sets and reps the API takes; the notice on the explanation below, the longest opener above."""
    name, done = "💪" * 80, [[100] * 30] * 3
    places = [(place // 20, 1000 + place) for place in range(140)]
    proposal = answered(
        *(
            (
                {**STALLED, "exercise_id": number, "weight_kg": 497.25, "reps": done},
                [
                    {**entry, "exercise_id": number, "day_index": day_index}
                    for entry in (
                        sets(10, 9),
                        reps((85, 97), (88, 100)),
                        load(400, 472.25),
                    )
                ],
            )
            for day_index, number in places
        ),
        exercises=[named(number, name) for _, number in places],
    )
    text = message(proposal, lang, tone, url=WEB, explain=True).text
    openers = SAVAGE_MAX[lang][Category.MAX_OPENER]
    longest = max(units(f"{opener}\n{text}") for opener in openers)
    # Fifteen of 140 places stand in it, each with the three changes of a stall.
    assert str(3 * 125) in text
    assert longest <= MAX_MESSAGE_LEN
