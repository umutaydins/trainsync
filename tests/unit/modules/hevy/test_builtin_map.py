"""P9.13, first criterion: every entry of the committed map of Hevy's built-in templates points at
a built-in slug of `seed_exercises.json`, no template appears twice, and each slug has one
template (`template_for` gives P9.17 exactly one)."""

import json
from importlib import resources

import pytest

from trainsync.modules.hevy.builtin_map import builtin_map, load_builtin_map, template_of_slug
from trainsync.modules.hevy.mapping import CREATED_PREFIX


def _seed_slugs() -> set[str]:
    text = (
        resources.files("trainsync.modules.training")
        .joinpath("seed_exercises.json")
        .read_text(encoding="utf-8")
    )
    return {exercise["slug"] for exercise in json.loads(text)}


def test_every_entry_points_at_a_built_in_slug() -> None:
    slugs = {entry.slug for entry in builtin_map().values()}
    assert slugs
    assert slugs <= _seed_slugs(), sorted(slugs - _seed_slugs())


def test_no_template_appears_twice() -> None:
    assert builtin_map()  # the committed file loads: a repeated template id refuses it
    twice = (
        '{"79D0BB3A": {"slug": "bench-press", "hevy_title": "Bench Press (Barbell)"},'
        ' "79D0BB3A": {"slug": "dip", "hevy_title": "Chest Dip"}}'
    )
    with pytest.raises(ValueError, match="appears twice"):
        load_builtin_map(twice)


def test_one_template_per_slug() -> None:
    assert len(template_of_slug()) == len(builtin_map())
    twice = (
        '{"79D0BB3A": {"slug": "bench-press", "hevy_title": "Bench Press (Barbell)"},'
        ' "0000BEEF": {"slug": "bench-press", "hevy_title": "Bench Press (Variant)"}}'
    )
    with pytest.raises(ValueError, match="appears twice"):
        load_builtin_map(twice)


def test_every_entry_has_its_hevy_title() -> None:
    for template_id, entry in builtin_map().items():
        assert entry.template_id == template_id
        assert isinstance(entry.hevy_title, str)
        assert entry.hevy_title.strip(), template_id
    with pytest.raises(ValueError, match="empty slug or title"):
        load_builtin_map('{"79D0BB3A": {"slug": "bench-press", "hevy_title": ""}}')
    with pytest.raises(ValueError, match="needs exactly"):
        load_builtin_map('{"79D0BB3A": {"slug": "bench-press"}}')


def test_no_built_in_slug_starts_with_the_created_prefix() -> None:
    """The sync names the exercises it makes `hevy-<template id>`: never a built-in's slug."""
    assert not [slug for slug in _seed_slugs() if slug.startswith(CREATED_PREFIX)]
