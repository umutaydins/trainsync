"""The numbers a text names, to check an explanation against what the model was sent (P9.7,
ADR 0047). Pure.

A number is read from its digits, with a point or a comma before the decimals, and from the number
words of the text's language up to the hundreds. It is taken without a sign: "5.9 % less" and "8-12"
hold none.

Not read: "one", "half", "twice", "both" and an ordinal ("the third session"). Nor is what the
sentence says of a number: a right number in a wrong sentence passes.
"""

# Turkish words below: the dotless i (U+0131) is a letter here, not a confusable.
# ruff: noqa: RUF001, RUF003

import json
import re
import unicodedata
from collections.abc import Iterable, Iterator
from decimal import ROUND_HALF_UP, Decimal

from trainsync.core.settings import BotLang

TENTH, WHOLE = Decimal("0.1"), Decimal(1)

# 82.5, 82,5 and 82; with more than one mark in a row it is a list: "5,5,4" names three.
_DIGITS = re.compile(r"\d+(?:[.,]\d+)*")
_AND_A_HALF = re.compile(r"(\d+)\s+(?:and a half|buçuk\w*)")
# The name of an estimate and no number: e1RM, 1RM, "1-rep max", "1 tekrar maksimumu".
_ONE_REP_MAX = re.compile(r"\be?1[ -]?rm\b|\b1[ -](?:rep|tekrar)\w*[ -]ma[xk]\w*")

_EN = (
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
    "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
)  # fmt: skip
_EN_TENS = ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_TR = ("bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz")
_TR_TENS = ("on", "yirmi", "otuz", "kırk", "elli", "altmış", "yetmiş", "seksen", "doksan")
_VALUES: dict[BotLang, dict[str, int]] = {
    "en": {
        **{word: n for n, word in enumerate(_EN, start=1)},
        **{word: 10 * n for n, word in enumerate(_EN_TENS, start=2)},
        "hundred": 100,
    },
    "tr": {
        **{word: n for n, word in enumerate(_TR, start=1)},
        **{word: 10 * n for n, word in enumerate(_TR_TENS, start=1)},
        "dörd": 4,  # "dörde"
        "yüz": 100,
    },
}
_EN_WORD, _TR_WORD = "|".join(_VALUES["en"]), "|".join(_VALUES["tr"])
# Number words in a row, read together: "a hundred and five" is no hundred and no five.
#
# Turkish puts its endings on the last of them: "üçe", "dörtten"; "-inci" makes an ordinal.
# "altında" is "below" and no six, and "yediğin" is what you eat. A ten and a hundred count only
# without an ending: "yüzde" is "percent", "yüzden" "therefore", and "ona" and "onun" are pronouns.
_IN_A_ROW: dict[BotLang, re.Pattern[str]] = {
    "en": re.compile(rf"\b(?:hundred and |(?:{_EN_WORD})[ -])*(?:{_EN_WORD})\b"),
    "tr": re.compile(
        rf"\b(?:(?:{_TR_WORD}) )*(?:(?:on|yüz|bir)\b"
        rf"|(?!on|yüz|bir|altın|yediğ)(?:{_TR_WORD})(?![ıiuü]?nc)\w*)"
    ),
}
_WORD: dict[BotLang, re.Pattern[str]] = {
    "en": re.compile(rf"\b(?:{_EN_WORD})\b"),
    "tr": re.compile(rf"\b(?:{_TR_WORD})"),
}


def named(text: str, lang: BotLang) -> set[Decimal]:
    """Every number the text names."""

    def digits(row: re.Match[str]) -> str:
        words = _WORD[lang].findall(row.group())
        return f" {' , '.join(str(n) for n in _values(_VALUES[lang][word] for word in words))} "

    plain = _ONE_REP_MAX.sub(" ", _lower(unicodedata.normalize("NFKC", text), lang))
    plain = _AND_A_HALF.sub(r"\1.5", _IN_A_ROW[lang].sub(digits, plain))
    return {number for token in _DIGITS.findall(plain) for number in _numbers(token)}


def _values(words: Iterable[int]) -> list[int]:
    """The numbers that words in a row name: "two hundred and fifty" one, "four five" two. A "one"
    by itself is not read: it is the article too."""
    found: list[int] = []
    for value in words:
        last = found[-1] if found else None
        if last and value == 100 and last < 10:
            found[-1] = last * value
        elif last and ((last % 100 == 0 and value < 100) or (last % 10 == 0 and value < 10)):
            found[-1] = last + value
        else:
            found.append(value)
    return [value for value in found if value > 1]


def sent(content: str) -> set[Decimal]:
    """Every number of a message to the model, a JSON object whose texts are English."""
    return set(_walk(json.loads(content, parse_int=Decimal, parse_float=Decimal)))


def grounded(text: str, lang: BotLang, content: str) -> bool:
    """Whether the text names no number but the message's: as it is there, or rounded to one
    decimal or to a whole."""
    known = sent(content)
    rounded = {n.quantize(to, ROUND_HALF_UP) for n in known for to in (TENTH, WHOLE)}
    return named(text, lang) <= known | rounded


def _lower(text: str, lang: BotLang) -> str:
    return (text.replace("İ", "i").replace("I", "ı") if lang == "tr" else text).lower()


def _numbers(token: str) -> list[Decimal]:
    parts = re.split("[.,]", token)
    return [Decimal(".".join(parts))] if len(parts) <= 2 else [Decimal(part) for part in parts]


def _walk(node: object) -> Iterator[Decimal]:
    """The values, not the keys."""
    if isinstance(node, Decimal):
        yield abs(node)
    elif isinstance(node, str):
        yield from named(node, "en")
    elif isinstance(node, dict):
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item)
