"""P9.7, ADR 0047: which numbers a text names, in digits and in words of its language, and whether
each is one of the numbers the model was sent. Pure."""

# Turkish words below: the dotless i (U+0131) is a letter here, not a confusable.
# ruff: noqa: RUF001

import json
from decimal import Decimal

import pytest

from trainsync.core.settings import BotLang
from trainsync.modules.proposals.llm.numbers import grounded, named, sent


def numbers(*values: str) -> set[Decimal]:
    return {Decimal(value) for value in values}


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("from 82.5 to 80 kg", ["82.5", "80"]),
        ("82,5 kg", ["82.5"]),
        ("4x7, 5×5 and 8–12 at 60kg", ["4", "7", "5", "8", "12", "60"]),
        ("-5.9 % (5.90)", ["5.9"]),
        ("12, 12 and 13", ["12", "13"]),
        ("5,5,4", ["5", "4"]),  # a list and no decimal
        ("on 13.12.2026", ["13", "12", "2026"]),
        ("72½ kg", ["721", "2"]),  # unreadable, and so never one that was sent
        ("10² reps", ["102"]),
        ("a one-rep max, an e1RM, your 1RM and a 1-rep max", []),
        ("3 sessions, 1 set less", ["3", "1"]),
    ],
)
def test_digits_are_read_with_either_mark(text: str, found: list[str]) -> None:
    assert named(text, "en") == numbers(*found)


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("Fifty kg", ["50"]),
        ("two or three sets", ["2", "3"]),
        ("ten, eleven, twelve and nineteen", ["10", "11", "12", "19"]),
        ("twenty-five and sixty two", ["25", "62"]),
        ("a hundred kilos", ["100"]),
        ("one hundred and five, two hundred", ["105", "200"]),
        ("four five reps", ["4", "5"]),
        ("seventy-two and a half, 80 and a half", ["72.5", "80.5"]),
        ("one set, at once, twice, half, both", []),
        ("the third of the last sessions", []),
        ("often, someone, weight, tension", []),
    ],
)
def test_english_number_words(text: str, found: list[str]) -> None:
    assert named(text, "en") == numbers(*found)


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("elli kg", ["50"]),
        ("ELLİ, KIRK", ["50", "40"]),
        ("dörtten üçe", ["4", "3"]),
        ("dörde, beşi, altıya, yediden, sekizer, dokuz", ["4", "5", "6", "7", "8", "9"]),
        ("on iki tekrar, yirmi beşe", ["12", "25"]),
        ("on tekrar", ["10"]),
        ("yüz kiloda, yüz on kilo, iki yüz elliye", ["100", "110", "250"]),
        ("iki üç set", ["2", "3"]),
        ("yetmiş iki buçuk, 80 buçuk kiloyla", ["72.5", "80.5"]),
        # "Below it", "percent", "therefore", "to it", "of it", "what you eat", "gold".
        ("altında, altına, yüzde, bu yüzden, ona, onun, yediğin, altın", []),
        ("ikinci, üçüncü, altıncı, onuncu seans", []),
        ("ön kol, kırık, belli", []),  # a forearm, broken, clear
        ("bir set, bir kez", []),
        ("tahmini 1RM, 1 tekrar maksimumu", []),
        ("%5,9 ve yüzde 5,9", ["5.9"]),
    ],
)
def test_turkish_number_words_with_their_endings(text: str, found: list[str]) -> None:
    assert named(text, "tr") == numbers(*found)


def test_the_words_are_those_of_the_text_s_language() -> None:
    """The Turkish "on" is ten, and an English word."""
    assert named("on altı tekrar, six reps", "en") == numbers("6")
    assert named("on altı tekrar, six reps", "tr") == numbers("16")


MESSAGE = json.dumps(
    {
        "why": "In each of the last two weeks fewer than 60% were trained.",
        "exercise": "One-Arm Dumbbell Row",
        "e7": {"before": 116.67, "after": 72.5, "difference": -5.94},
        "reps": [[5, 4], []],
        "none": None,
        "flag": True,
    }
)


def test_what_was_sent_is_every_value_and_no_key() -> None:
    assert sent(MESSAGE) == numbers("2", "60", "116.67", "72.5", "5.94", "5", "4")


@pytest.mark.parametrize(
    ("text", "lang", "holds"),
    [
        ("116.67 kg", "en", True),
        ("116.7 kg", "en", True),
        ("117 kg", "en", True),
        ("116 kg", "en", False),  # cut off, not rounded
        ("116.6 kg", "en", False),
        ("72.50 kg", "en", True),
        ("73 kg", "en", True),  # 72.5 to a whole, as it is taught
        ("72 kg", "en", False),
        ("5.9 % and 6 %", "en", True),
        ("5.94 %", "en", True),
        ("-5.9 %", "en", True),
        ("5.8 %", "en", False),
        ("82.5 kg", "en", False),
        ("82,5 kg", "tr", False),
        ("fifty", "en", False),
        ("elli", "tr", False),
        ("sixty", "en", True),
        ("altmış", "tr", True),
        ("No number at all.", "en", True),
        # One wrong number among right ones.
        ("5, 4 and 3 reps", "en", False),
    ],
)
def test_a_text_is_grounded_when_each_number_was_sent_or_is_one_rounded(
    text: str, lang: BotLang, holds: bool
) -> None:
    assert grounded(text, lang, MESSAGE) is holds
