"""P9.7, ADR 0047: the checks of an explanation over whole texts, as a model would write them for
proposals the rules make. Written by hand: no model was asked. Pure.

A good text that is refused costs the user a call and gives them nothing, so as many good ones are
here as wrong ones.
"""

# Turkish words below: the dotless i (U+0131) is a letter here, not a confusable.
# ruff: noqa: RUF001

from typing import Any

import pytest

from tests.support.reviews import ID, LIBRARY
from trainsync.core.settings import BotLang
from trainsync.modules.proposals.changes import stored_changes, stored_reasons
from trainsync.modules.proposals.llm.explain import flaw_of
from trainsync.modules.proposals.llm.explanation_facts import explanation_facts

NAMES = {lift.id: lift.name for lift in LIBRARY.values()}
SQUAT, BENCH, ROW, PRESS = (
    ID[slug] for slug in ("back-squat", "bench-press", "barbell-row", "overhead-press")
)


def change(kind: str, exercise_id: int, before: object, after: object) -> dict[str, Any]:
    entry = {"type": kind, "day_index": 0, "position": 0, "exercise_id": exercise_id}
    return {"change": {**entry, "before": before, "after": after}, "reason": 0, "minor": False}


def reps(low: int, high: int) -> dict[str, int]:
    return {"rep_min": low, "rep_max": high}


# Bench press, 5 x 5 at 80 kg three times without a gain: 4 x 8 at 72.5 kg.
STALL = (
    [
        change("sets_changed", BENCH, 5, 4),
        change("reps_changed", BENCH, reps(5, 5), reps(8, 8)),
        change("weight_changed", BENCH, 60.0, 72.5),
    ],
    {
        "rule": "stalled_lift",
        "exercise_id": BENCH,
        "weight_kg": 80.0,
        "reps": [[5, 5, 5, 5, 5], [5, 5, 5, 5, 5], [5, 5, 5, 5, 4]],
        "action": "reps",
        "to_kg": 72.5,
    },
)
HARD = (
    [change("sets_changed", SQUAT, 3, 2), change("weight_changed", SQUAT, 80.0, 90.0)],
    {
        "rule": "deload",
        "exercise_id": SQUAT,
        "trigger": "rpe",
        "rep_min": 3,
        "reps": [[5, 5, 5], [4, 4, 4]],
        "e1rm_kg": [116.67, 113.33],
        "average_rpe": 9.5,
        "from_kg": 100.0,
        "to_kg": 90.0,
    },
)
MISSED = (
    [change("sets_changed", PRESS, 4, 3), change("weight_changed", PRESS, 42.5, 43.75)],
    {
        "rule": "deload",
        "exercise_id": PRESS,
        "trigger": "missed_rep_min",
        "rep_min": 6,
        "reps": [[6, 6, 5, 4], [6, 5, 5, 4]],
        "from_kg": 48.75,
        "to_kg": 43.75,
    },
)
PAST = (
    [change("weight_changed", ROW, 80.0, 105.0)],
    {
        "rule": "overperformance",
        "exercise_id": ROW,
        "rep_max": 10,
        "reps": [[12, 12, 12], [13, 12, 12]],
        "from_kg": 100.0,
        "to_kg": 105.0,
    },
)
WEEKS = (
    [change("sets_changed", SQUAT, 4, 3), change("rest_changed", SQUAT, 180, 120)],
    {
        "rule": "low_adherence",
        "weeks": [
            {"week_start": "2026-11-30", "planned": 4, "done": 2},
            {"week_start": "2026-12-07", "planned": 4, "done": 1},
        ],
        "action": "fewer_days",
        "days_per_week": 4,
    },
)
CUT = (
    [change("sets_changed", SQUAT, 4, 3)],
    {
        "rule": "goal_volume_cut",
        "goal_id": 7,
        "trend_kg": 81.3,
        "target_kg": 74.6,
        "strength_change_pct": -5.9,
    },
)
FEW = (
    [change("sets_changed", BENCH, 2, 3)],
    {"rule": "volume_rebalance", "muscle": "chest", "weekly_sets": 5, "bound": 6},
)
DRAFT = (
    [
        change("reps_changed", BENCH, reps(6, 10), reps(8, 12)),
        change("weight_changed", BENCH, 60.0, 71.25),
    ],
    {
        "rule": "llm_draft",
        "exercise_id": BENCH,
        "muscle": "chest",
        "weekly_sets_before": 14,
        "weekly_sets_after": 14,
        "from_kg": 77.5,
    },
)
Case = tuple[list[dict[str, Any]], dict[str, Any]]


def flaw(case: Case, lang: BotLang, text: str) -> str | None:
    changes, reason = case
    stored = stored_reasons([{"atomic": False, **reason}])
    return flaw_of(text, lang, explanation_facts(stored_changes(changes), stored, NAMES, lang))


@pytest.mark.parametrize(
    ("case", "text"),
    [
        (
            STALL,
            "Bench Press stayed at 80 kg for 3 sessions without more reps. The proposal goes to "
            "4 sets of 8 at 72.5 kg, so that the next sessions can add reps again.",
        ),
        (
            STALL,
            "Your bench press has been at 80 kg for three sessions. Going from 5x5 to 4x8 at "
            "72.5 kg, 7.5 kg less, makes room for more reps.",
        ),
        (STALL, "Bench Press: 80 kg × 5, 5, 5, 5, 4 at last. The proposal is 4×8 at 72.5 kg."),
        (
            HARD,
            "Your estimated 1RM on the Back Squat went from 116.7 to 113.3 kg, and you rated the "
            "sets 9.5 on average. The proposal is 2 sets at 90 kg, so that you can recover.",
        ),
        (
            HARD,
            "The Back Squat became harder: from 5 reps a set to 4, at 100 kg both times. Taking "
            "10 kg and 1 set off leaves time to recover.",
        ),
        (
            MISSED,
            "Some sets of the Overhead Press fell short of the planned 6 reps in both sessions. "
            "With 5 kg less, 43.75 kg, and 3 sets the planned reps are within reach.",
        ),
        (
            PAST,
            "You did 12 to 13 reps in every set of Barbell Row at 100 kg, and at most 10 are "
            "planned. The app proposes 105 kg for the next session.",
        ),
        (
            WEEKS,
            "In the last 2 weeks you trained on 2 and on 1 of the 4 planned days, less than 60%. "
            "The app proposes a program with three days a week instead of four.",
        ),
        (WEEKS, "The rest at the Back Squat goes from 180 to 120 seconds, with 60 seconds less."),
        (
            CUT,
            "The estimated max of your main lifts fell by 5.9% within the last 4 weeks. The app "
            "proposes 1 set less for the Back Squat, so that recovery can catch up.",
        ),
        (
            FEW,
            "Your program plans 5 sets a week for the chest, and the app plans at least 6. The "
            "proposal goes from 2 to 3 sets of Bench Press.",
        ),
        (
            DRAFT,
            "You asked for changes, and an AI model drafted this one: 8-12 reps at 71.25 kg "
            "instead of 6-10 at 77.5 kg. The chest stays at 14 sets a week.",
        ),
    ],
)
def test_a_good_english_text_passes(case: Case, text: str) -> None:
    assert flaw(case, "en", text) is None


@pytest.mark.parametrize(
    ("case", "text"),
    [
        (STALL, "Bench Press stayed at 82.5 kg. The proposal is 4 sets of 8 at 72.5 kg."),
        (STALL, "The proposal goes to 4 sets of 8 at 70 kg."),
        (STALL, "The proposal lowers the weight to seventy kilograms."),
        (STALL, "The proposal is 4 sets of 10 reps at 72.5 kg."),
        (STALL, "Aim for one hundred and five kg by the end of the month."),
        (STALL, "The proposal is 72.5 kg, about 9% lighter."),
        (HARD, "The estimated one-rep max fell from 116.7 to 112.3 kg."),
        (HARD, "The proposal lowers the weight to 85,5 kg."),
        (MISSED, "The app proposes 43 kg and 3 sets."),
        (PAST, "The proposal raises the weight by 7.5 kg."),
        (PAST, "The proposal raises the weight to a hundred and ten kg."),
        (WEEKS, "The program goes from 5 days to 4."),
        (CUT, "The estimated max fell by 9.5%."),
        (FEW, "That brings the chest to 8 sets a week."),
        (DRAFT, "The Bench Press moves to 8-15 reps."),
    ],
)
def test_an_english_text_with_a_number_of_its_own_is_refused(case: Case, text: str) -> None:
    assert flaw(case, "en", text) == "ungrounded"


@pytest.mark.parametrize(
    ("case", "text"),
    [
        (
            STALL,
            "Bench Press 3 seanstır 80 kg'da kaldı ve tekrar sayısı artmadı. Öneri, 72,5 kg ile "
            "4 set 8 tekrara geçiyor; böylece yeniden tekrar ekleyebilirsin.",
        ),
        (
            STALL,
            "Bench Press üç seanstır aynı ağırlıkta. 5x5 yerine yetmiş iki buçuk kilogramla dört "
            "set sekiz tekrar, ilerlemek için yeni bir yol açar.",
        ),
        (
            STALL,
            "Öneri tekrar aralığını 5'ten 8'e çıkarıyor, 1 set azaltıyor ve ağırlığı 7,5 kg "
            "düşürüyor. Bu yüzden ilk seans daha kolay gelebilir.",
        ),
        (
            HARD,
            "Back Squat'ın tahmini 1RM değeri 116,7 kg'dan 113,3 kg'a indi ve ortalama RPE 9,5 "
            "oldu. Öneri 90 kg ile 2 set; amaç toparlanman.",
        ),
        (
            HARD,
            "Son iki seansta 100 kg ile 5 tekrardan 4 tekrara indin. Öneri ağırlığı 10 kg, set "
            "sayısını 1 azaltıyor.",
        ),
        (
            MISSED,
            "Overhead Press'in bazı setleri planlanan 6 tekrarın altında kaldı. Öneri 48,75 kg "
            "yerine 43,75 kg ve 4 set yerine 3 set.",
        ),
        (
            PAST,
            "Barbell Row'un her setinde planlanan en fazla 10 tekrarı geçtin: 100 kg ile 12 ya da "
            "13 tekrar. Öneri ağırlığı 5 kg artırıp 105 kg yapıyor.",
        ),
        (
            WEEKS,
            "Son 2 haftada planlanan 4 günün önce 2'sinde, sonra 1'inde çalıştın; bu yüzde "
            "60'ından az. Uygulama haftada 3 günlük bir program öneriyor.",
        ),
        (WEEKS, "Back Squat'ta dinlenme 180 saniyeden 120 saniyeye iniyor, 60 saniye kısalıyor."),
        (
            CUT,
            "Ana hareketlerinin tahmini maksimumu son 4 haftada %5,9 düştü. Öneri Back Squat'ı "
            "4 setten 3 sete indiriyor; amaç toparlanmaya yer açmak.",
        ),
        (
            FEW,
            "Programında göğüs için haftada 5 set var, uygulama en az 6 set planlıyor. Öneri "
            "Bench Press'i 2 setten 3 sete çıkarıyor.",
        ),
        (
            DRAFT,
            "Değişiklik istedin, bunu bir yapay zekâ modeli hazırladı: 77,5 kg ile 6-10 tekrar "
            "yerine 71,25 kg ile 8-12 tekrar. Göğüs haftada 14 sette kalıyor.",
        ),
    ],
)
def test_a_good_turkish_text_passes(case: Case, text: str) -> None:
    assert flaw(case, "tr", text) is None


@pytest.mark.parametrize(
    ("case", "text"),
    [
        (STALL, "Bench Press 82,5 kg'da kaldı. Öneri 72,5 kg ile 4 set 8 tekrar."),
        (STALL, "Bench Press elli kilogramda kaldı."),
        (STALL, "Öneri yetmiş kilogramla dört set."),
        (STALL, "Öneri 72,5 kg ile 4 set on tekrar."),
        (STALL, "Bench Press altı seanstır aynı ağırlıkta."),
        (STALL, "Ay sonuna kadar yüz beş kilogramı hedefle."),
        (HARD, "Tahmini maksimum 116,7 kg'dan 112,3 kg'a düştü."),
        (HARD, "Öneri ağırlığı 85,5 kg'a indiriyor."),
        (MISSED, "Setler planlanan en az sekiz tekrarın altında kaldı."),
        (PAST, "Öneri ağırlığı 7,5 kg artırıyor."),
        (PAST, "Öneri ağırlığı yüz on kilograma çıkarıyor."),
        (WEEKS, "Program haftada beş günden 4 güne iniyor."),
        (CUT, "Tahmini maksimum yüzde 9,5 düştü."),
        (FEW, "Böylece göğüs haftada 8 sete ulaşır."),
        (DRAFT, "Bench Press 8-15 tekrara geçiyor."),
    ],
)
def test_a_turkish_text_with_a_number_of_its_own_is_refused(case: Case, text: str) -> None:
    assert flaw(case, "tr", text) == "ungrounded"


@pytest.mark.parametrize(
    ("text", "guard_rail"),
    [
        ("Öneri 80 kiloluk setlerden 72,5 kg'a iniyor.", "body"),
        ("4 sete dönmek öneriliyor.", "slur"),
    ],
)
def test_the_word_lists_refuse_two_plain_turkish_words(text: str, guard_rail: str) -> None:
    """ "An 80-kilo set" and "to go back": both are good texts. The lists are the bot's too
    (ADR 0030) and stay; the instructions ask the model for other words. When this fails because a
    list has learned better, that line of `EXPLANATION_PROMPT` can go."""
    assert flaw(STALL, "tr", text) == guard_rail


def test_the_weight_on_the_bar_is_no_word_on_the_body() -> None:
    """A line of the coach may not say these (`violations(line=True)`), a factual answer may."""
    assert flaw(STALL, "en", "Your weight goes from 80 to 72.5 kg.") is None
    assert flaw(STALL, "tr", "Öneri 7,5 kilo daha hafif.") is None


def test_a_right_number_in_a_wrong_sentence_passes() -> None:
    """What the check does not see (ADR 0047): every client shows the reason beside the text."""
    assert flaw(STALL, "en", "The proposal goes from 4 sets to 5 and from 72.5 kg to 80.") is None
    assert flaw(STALL, "en", "The proposal halves the weight.") is None
