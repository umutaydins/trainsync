"""P9.7: the schema that binds a draft (ADR 0047), as the structured outputs take it."""

from collections.abc import Iterator
from typing import Any

import anthropic

from trainsync.integrations.anthropic.draft_schema import DRAFT_SCHEMA, DraftAnswer


def _schemas(schema: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """The schema and every one inside it."""
    yield schema
    for inner in (*schema.get("properties", {}).values(), *schema.get("anyOf", [])):
        yield from _schemas(inner)
    if "items" in schema:
        yield from _schemas(schema["items"])


def test_the_sdk_changes_nothing_in_it() -> None:
    """`transform_schema` rewrites what structured outputs do not promise to take."""
    assert anthropic.transform_schema(DRAFT_SCHEMA) == DRAFT_SCHEMA


def test_every_object_is_closed_and_requires_each_field() -> None:
    objects = [s for s in _schemas(DRAFT_SCHEMA) if s.get("type") == "object"]
    assert len(objects) == 5  # the answer and the four kinds of change
    for schema in objects:
        assert schema["additionalProperties"] is False
        assert schema["required"] == list(schema["properties"])


def test_an_answer_is_read_back_by_the_fields_of_the_schema() -> None:
    assert list(DraftAnswer.model_fields) == DRAFT_SCHEMA["required"]
