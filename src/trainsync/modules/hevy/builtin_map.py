"""The committed map of Hevy's built-in exercise templates to trainsync's built-in exercises.

`builtin_map.json` is one JSON object keyed by Hevy template id. Each entry holds exactly `slug`, a
built-in slug of `modules/training/seed_exercises.json`, and `hevy_title`, the template's title as
the owner's template list had it on 2026-12-09, so that a reader can check the pair and a renamed
template shows. One template per slug, so that `template_for` gives one template for a built-in
exercise. Keyed by id because built-in template ids are the same on every account
(docs/research/hevy-builtin-template-ids.md, section 1 and implication 2;
docs/research/hevy-real-api-observations.md, section 4). Only trainsync's own pairs are committed,
never Hevy's catalogue.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from importlib import resources
from types import MappingProxyType

FIELDS = frozenset({"slug", "hevy_title"})


@dataclass(frozen=True)
class BuiltinTemplate:
    template_id: str
    slug: str
    hevy_title: str


def _refuse_repeated_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """`json.loads` keeps the last of two equal keys without a word; the map refuses them."""
    found: dict[str, object] = {}
    for key, value in pairs:
        if key in found:
            raise ValueError(f"builtin map: key {key!r} appears twice")
        found[key] = value
    return found


def load_builtin_map(text: str) -> Mapping[str, BuiltinTemplate]:
    """The map in `text`, by template id. Refuses a repeated template id, a repeated slug and an
    entry without exactly `slug` and `hevy_title` as non-empty strings."""
    raw = json.loads(text, object_pairs_hook=_refuse_repeated_keys)
    if not isinstance(raw, dict):
        raise ValueError("builtin map: not a JSON object")
    templates: dict[str, BuiltinTemplate] = {}
    slugs: set[str] = set()
    for template_id, entry in raw.items():
        if not isinstance(entry, dict) or set(entry) != FIELDS:
            raise ValueError(f"builtin map: {template_id!r} needs exactly {sorted(FIELDS)}")
        slug, title = entry["slug"], entry["hevy_title"]
        if not (isinstance(slug, str) and slug and isinstance(title, str) and title):
            raise ValueError(f"builtin map: {template_id!r} has an empty slug or title")
        if slug in slugs:
            raise ValueError(f"builtin map: slug {slug!r} appears twice")
        slugs.add(slug)
        templates[template_id] = BuiltinTemplate(template_id, slug, title)
    return MappingProxyType(templates)


@cache
def builtin_map() -> Mapping[str, BuiltinTemplate]:
    """The committed map, by Hevy template id."""
    source = resources.files("trainsync.modules.hevy").joinpath("builtin_map.json")
    return load_builtin_map(source.read_text(encoding="utf-8"))


@cache
def template_of_slug() -> Mapping[str, BuiltinTemplate]:
    """The committed map, by trainsync slug: one template for each slug in it."""
    return MappingProxyType({t.slug: t for t in builtin_map().values()})
