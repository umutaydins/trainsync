"""P9.6, ADR 0046 (row C of docs/log/P9.6-brief.md): every text about nutrition is neutral, in both
languages and every tone.

The texts are the API's own (descriptions, field names, codes, examples), the note on a target below
the BMR and the neutral layer of the message packs. They are found by walking the models, the API
document and the packs, so a new one is scanned without anybody adding it here. The food roasts of
ADR 0032 were asked for and stay; they are told apart by where they live: no line of a tone pack or
of the savage coach may speak of calories or protein, so such a text can only be where this test
reads it.
"""

# Turkish words below: the dotless i (U+0131) is a letter here, not a confusable.
# ruff: noqa: RUF001

import re
from collections.abc import Iterator
from decimal import Decimal
from types import ModuleType
from typing import Any

import pytest
from pydantic import BaseModel

from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.coach import guardrails
from trainsync.modules.coach.lines import SAVAGE, SAVAGE_MAX
from trainsync.modules.coach.packs import NEUTRAL_TEXTS, PACKS
from trainsync.modules.nutrition.energy import target_warning
from trainsync.modules.nutrition.schemas import tdee
from trainsync.modules.proposals.nutrition import changes


def _words(*patterns: str) -> re.Pattern[str]:
    """Matched from a word's start on folded text, as the guardrails match (`guardrails.fold`)."""
    return re.compile(r"\b(?:" + "|".join(patterns) + ")")


REFUSED: dict[str, tuple[re.Pattern[str], ...]] = {
    "verdict": (
        _words(
            r"good\b",
            r"bad\b",
            r"cheat",
            r"junk",
            r"guilt",
            r"fail",
            r"excess",
            r"too (?:much|many|little|few)\b",
            r"deserve",
        ),
        _words(r"iyi", r"kotu", r"kacamak", r"suclu", r"gunah", r"basarisiz", r"asiri"),
    ),
    "body": (
        guardrails.BODY_SHAMING,
        _words(r"overweight", r"underweight", r"slim", r"(?:ideal|low) weight"),
        _words(r"zayif", r"fazla kilo", r"ideal kilo"),
    ),
    "restriction": (guardrails.CALORIE_PUNISHMENT,),
    "command": (_words(r"should\b", r"allowed\b", r"forbidden\b"), _words(r"yasak")),
}
# The macronutrient in a field's name (`fat_g`, `fat_100g`) and in the title made from it.
FAT_OF_A_FOOD = re.compile(r"\bfat (?:100)?g\b")


def refused(text: str) -> set[tuple[str, str]]:
    """The group and the word of every refused word in `text`; a code is read word by word."""
    folded = FAT_OF_A_FOOD.sub("", guardrails.fold(text.replace("_", " ")))
    return {
        (group, match.group())
        for group, patterns in REFUSED.items()
        for pattern in patterns
        for match in pattern.finditer(folded)
    }


def _strings(node: object) -> Iterator[str]:
    """Every string of a JSON document, the keys too."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from _strings(value)
    elif isinstance(node, list):
        for item in node:
            yield from _strings(item)


def _models(module: ModuleType) -> dict[str, type[BaseModel]]:
    """The models a module defines itself."""
    return {
        name: value
        for name, value in vars(module).items()
        if isinstance(value, type)
        and issubclass(value, BaseModel)
        and value.__module__ == module.__name__
    }


@pytest.mark.parametrize(
    ("text", "group"),
    [
        ("You ate too much", "verdict"),
        ("too_few_logged_days", "verdict"),
        ("Kötü bir gün", "verdict"),
        ("for someone overweight", "body"),
        ("low_weight", "body"),
        ("Ideal kilo", "body"),
        ("a fat person", "body"),
        ("eat less today", "restriction"),
        ("öğün atla", "restriction"),
        ("You should stop", "command"),
        ("Tatlı yasak", "command"),
    ],
)
def test_the_scan_refuses_a_word_of_each_group_in_both_languages(text: str, group: str) -> None:
    assert {found for found, _ in refused(text)} == {group}


def test_the_scan_takes_the_macronutrient_for_what_it_is() -> None:
    assert refused("fat_g") == refused("Fat 100G") == set()


@pytest.mark.parametrize(
    ("module", "names"),
    [
        (tdee, {"TdeeOut", "TdeeWindowOut"}),
        (
            changes,
            {
                "KcalTargetChanged",
                "ProteinTargetChanged",
                "EnergyTargetReason",
                "ProteinTargetReason",
            },
        ),
    ],
    ids=["the estimate", "a target's proposal"],
)
def test_every_text_of_the_estimate_and_of_a_proposed_target_is_neutral(
    module: ModuleType, names: set[str]
) -> None:
    models = _models(module)
    assert names <= set(models)
    found = {
        (text, word)
        for model in models.values()
        for text in _strings(model.model_json_schema())
        for word in refused(text)
    }
    assert found == set()


# The framework's own words on an input the route refuses, in the example of a 422.
NOT_OURS = {("Input should be less than or equal to 200", ("command", "should"))}


@pytest.mark.parametrize("prefix", ["/v1/nutrition", "/v1/proposals"])
def test_every_operation_on_nutrition_and_on_proposals_is_documented_neutrally(
    settings: Settings, prefix: str
) -> None:
    """With every schema the operations lead to."""
    spec = create_app(settings).openapi()
    schemas: dict[str, Any] = spec["components"]["schemas"]
    texts: set[str] = set()
    todo: list[object] = [
        {path: ops} for path, ops in spec["paths"].items() if path.startswith(prefix)
    ]
    assert todo
    while todo:
        new = set(_strings(todo.pop())) - texts
        texts |= new
        todo += [schemas[name] for name in schemas if f"#/components/schemas/{name}" in new]
    assert {(text, word) for text in texts for word in refused(text)} == NOT_OURS


def test_the_note_on_a_target_below_the_bmr_is_neutral() -> None:
    note = target_warning(1500, Decimal("1755.0"))
    assert note is not None
    assert refused(note) == set()


# Older than this task and neutral in their place: the first two stand beside a roast of ADR 0032,
# the third in the reply to someone in distress ("if logging does you good").
EXEMPT = {
    ("en", "food.move.logged", "good"),
    ("tr", "food.move.logged", "iyi"),
    ("tr", "safety.distress", "iyi"),
}


def test_every_neutral_text_is_neutral_in_both_languages() -> None:
    """Equal, not less: an exemption that nobody needs any more fails here."""
    found = {
        (lang, key.value, word)
        for lang, texts in NEUTRAL_TEXTS.items()
        for key, text in texts.items()
        for _, word in refused(text)
    }
    assert found == EXEMPT


NUTRITION = _words(r"kcal", r"calorie", r"kalori", r"protein", r"tdee")


def test_no_tone_and_no_savage_line_speaks_of_calories_or_protein() -> None:
    lines = [
        template
        for pack in PACKS.values()
        for variants in pack.texts.values()
        for template in variants
    ]
    lines += [
        line
        for pools in (SAVAGE, SAVAGE_MAX)
        for pool in pools.values()
        for texts in pool.values()
        for line in texts
    ]
    assert len(lines) > 500
    assert [line for line in lines if NUTRITION.search(guardrails.fold(line))] == []
