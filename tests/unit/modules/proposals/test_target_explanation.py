"""P9.7, ADR 0047: the fixed text on why a calorie or protein target is proposed, word for word in
both languages. Pure. `test_neutral_texts.py` finds the templates by itself and reads them for a
verdict, a word on the body or a command.
"""

# Turkish words below: the dotless i (U+0131) is a letter here, not a confusable.
# ruff: noqa: RUF001

from typing import Any, get_args

import pytest

from trainsync.core.settings import BotLang
from trainsync.modules.proposals.nutrition.changes import (
    CAPPED_PROTEIN_REASON_EXAMPLE,
    ENERGY_REASON_EXAMPLE,
    PROTEIN_REASON_EXAMPLE,
    Limit,
    stored_target_reasons,
    stored_targets,
)
from trainsync.modules.proposals.nutrition.explanation import targets_text

# The example's person: an estimate of 2522.2 kcal, a BMR of 1755.0, 2290.0 logged a day, 80 kg.
BASIS = {
    "en": "The calories are worked out from your food log, your scale readings and the goal you "
    "set for the scale.",
    "tr": "Kaloriler yiyecek kaydından, tartı ölçümlerinden ve tartı için koyduğun hedeften "
    "hesaplanır.",
}
GAPS = {
    "en": "When food is missing from the log, the estimate is too low, and so is the target.",
    "tr": "Kayıtta eksik yiyecek varsa tahmin olduğundan düşük çıkar, hedef de öyle.",
}


def kcal(
    after: int, *limits: str, before: int | None = 2400, lang: BotLang = "en", **numbers: Any
) -> str:
    """The text on a calorie target alone."""
    change = {"type": "kcal_target_changed", "before": before, "after": after}
    return targets_text(
        stored_targets([{"change": change, "reason": 0, "minor": False}]),
        stored_target_reasons([{**ENERGY_REASON_EXAMPLE, "limits": limits, **numbers}]),
        lang,
    )


def between(text: str, lang: BotLang = "en") -> str:
    """Without the first sentence and the last, which every text on calories has."""
    assert text.startswith(f"{BASIS[lang]} ")
    assert text.endswith(f" {GAPS[lang]}")
    return text.removeprefix(f"{BASIS[lang]} ").removesuffix(f" {GAPS[lang]}")


@pytest.mark.parametrize(
    ("after", "tdee", "english", "turkish"),
    [
        (
            2250,
            2522.2,
            "You burn an estimated 2522 kcal a day. The proposed target is 2250 kcal a day, "
            "272 kcal below that estimate.",
            "Günde tahminen 2522 kcal yakıyorsun. Önerilen hedef günde 2250 kcal: bu tahminin "
            "272 kcal altında.",
        ),
        (
            2550,
            2522.5,
            "You burn an estimated 2523 kcal a day. The proposed target is 2550 kcal a day, "
            "27 kcal above that estimate.",
            "Günde tahminen 2523 kcal yakıyorsun. Önerilen hedef günde 2550 kcal: bu tahminin "
            "27 kcal üstünde.",
        ),
        # 0.4 kcal above it, and the same in the numbers that are shown.
        (
            2520,
            2519.6,
            "You burn an estimated 2520 kcal a day. The proposed target is 2520 kcal a day, "
            "the same as that estimate.",
            "Günde tahminen 2520 kcal yakıyorsun. Önerilen hedef günde 2520 kcal: bu tahminle "
            "aynı.",
        ),
    ],
    ids=["below", "above", "the same"],
)
def test_the_estimate_the_target_and_the_distance(
    after: int, tdee: float, english: str, turkish: str
) -> None:
    assert between(kcal(after, tdee_kcal=tdee)) == english
    assert between(kcal(after, tdee_kcal=tdee, lang="tr"), "tr") == turkish


LIMITS: list[tuple[Limit, str, str]] = [
    (
        "bmr",
        "It is not below 1755 kcal, about what you burn at rest.",
        "Dinlenirken yaktığın yaklaşık 1755 kcal değerinin altında değil.",
    ),
    (
        "least_intake",
        "It is not below the least the app proposes for a day.",
        "Uygulamanın bir gün için önerdiği en düşük değerin altında değil.",
    ),
    (
        "deficit",
        "It is at most 25% below that estimate.",
        "Bu tahminin en fazla %25 altında.",
    ),
    # 0.75 % of 81 kg is 0.6075 kg.
    (
        "weekly_loss",
        "The app plans no loss of more than 0.61 kg a week.",
        "Uygulama haftada 0,61 kg üstünde bir kayıp planlamaz.",
    ),
    ("no_deficit", "It is not below that estimate.", "Bu tahminin altında değil."),
    (
        "surplus",
        "It is at most 15% above that estimate.",
        "Bu tahminin en fazla %15 üstünde.",
    ),
    (
        "step",
        "A target moves by at most 150 kcal at a time, and it was 2400 kcal.",
        "Bir hedef tek seferde en fazla 150 kcal değişir; önceki hedef 2400 kcal idi.",
    ),
]


@pytest.mark.parametrize(("limit", "english", "turkish"), LIMITS, ids=[name for name, *_ in LIMITS])
def test_every_limit_says_what_it_holds(limit: Limit, english: str, turkish: str) -> None:
    """Nothing but that: the one for a low BMI speaks of no BMI, no weight and no reason."""
    plain = {lang: kcal(2250, trend_kg=81.0, lang=lang) for lang in ("en", "tr")}
    with_it = {lang: kcal(2250, limit, trend_kg=81.0, lang=lang) for lang in ("en", "tr")}
    assert between(with_it["en"]) == f"{between(plain['en'])} {english}"
    assert between(with_it["tr"], "tr") == f"{between(plain['tr'], 'tr')} {turkish}"


def test_no_limit_is_left_out() -> None:
    assert [name for name, *_ in LIMITS] == list(get_args(Limit))


@pytest.mark.parametrize(
    ("before", "after", "english", "turkish"),
    [
        # 2290.0 logged a day: one step below it is 2140.
        (
            None,
            2140,
            "A first target lies at most 150 kcal from what you logged, 2290 kcal a day on "
            "average.",
            "İlk hedef, kaydettiğin günlerin ortalamasından (2290 kcal) en fazla 150 kcal uzakta "
            "olur.",
        ),
        # From 1200 a step leads to 1350, below the BMR: the limit and not the step decided.
        (
            1200,
            1760,
            "A target moves by at most 150 kcal at a time, but another of these limits asked for a "
            "larger change.",
            "Bir hedef tek seferde en fazla 150 kcal değişir, ama bu sınırlardan bir başkası daha "
            "büyük bir değişiklik gerektirdi.",
        ),
        (
            None,
            2130,
            "A target moves by at most 150 kcal at a time, but another of these limits asked for a "
            "larger change.",
            "Bir hedef tek seferde en fazla 150 kcal değişir, ama bu sınırlardan bir başkası daha "
            "büyük bir değişiklik gerektirdi.",
        ),
    ],
    ids=["a first target", "more than a step", "a first target, more than a step"],
)
def test_the_step_is_never_said_of_a_target_that_moved_by_more(
    before: int | None, after: int, english: str, turkish: str
) -> None:
    assert between(kcal(after, "step", before=before)).endswith(f". {english}")
    assert between(kcal(after, "step", before=before, lang="tr"), "tr").endswith(f". {turkish}")


def test_several_limits_stand_in_the_order_of_the_reason() -> None:
    text = between(kcal(1760, "bmr", "weekly_loss", "step", before=1200))
    places = [text.index(part) for part in ("at rest.", "no loss of more than", "at a time")]
    assert places == sorted(places)


def test_what_the_goal_alone_asks_for_is_not_shown() -> None:
    for lang in ("en", "tr"):
        text = kcal(2250, *get_args(Limit), aimed_kcal=2082.2, lang=lang)
        assert "2082" not in text
        # Nor the goal, nor the weight it is computed with.
        assert "75" not in text.replace("1755", "")
        assert "80" not in text


def test_the_protein_in_both_languages_after_the_calories() -> None:
    changes = stored_targets(
        [
            {
                "change": {"type": "kcal_target_changed", "before": 2400, "after": 2250},
                "reason": 0,
                "minor": False,
            },
            {
                "change": {"type": "protein_target_changed", "before": 120, "after": 130},
                "reason": 1,
                "minor": False,
            },
        ]
    )
    reasons = stored_target_reasons([ENERGY_REASON_EXAMPLE, PROTEIN_REASON_EXAMPLE])
    calories, protein = targets_text(changes, reasons, "en").split("\n\n")
    assert calories.startswith(BASIS["en"])
    assert protein == (
        "The proposed protein target is 130 g a day. That is the low end of the range the app "
        "uses for 80 kg, 128 g to 176 g, rounded up."
    )
    assert targets_text(changes, reasons, "tr").split("\n\n")[1] == (
        "Önerilen protein hedefi günde 130 g. Bu, uygulamanın 80 kg için kullandığı 128 g ile "
        "176 g aralığının yukarı yuvarlanmış alt ucudur."
    )


def test_a_protein_target_alone_names_the_weight_that_counts_and_not_the_trend() -> None:
    """Of 104 kg the range counts 97.2. The text does not say why, and speaks of no log."""
    change = {"type": "protein_target_changed", "before": None, "after": 160}
    changes = stored_targets([{"change": change, "reason": 0, "minor": False}])
    reasons = stored_target_reasons([CAPPED_PROTEIN_REASON_EXAMPLE])
    assert targets_text(changes, reasons, "en") == (
        "The proposed protein target is 160 g a day. That is the low end of the range the app "
        "uses for 97.2 kg, 155.5 g to 213.8 g, rounded up."
    )
    assert targets_text(changes, reasons, "tr") == (
        "Önerilen protein hedefi günde 160 g. Bu, uygulamanın 97,2 kg için kullandığı 155,5 g ile "
        "213,8 g aralığının yukarı yuvarlanmış alt ucudur."
    )
