"""The JSON schema that binds the model's answer to a wish for changes (P9.7, ADR 0047), sent as
`output_config.format`.

It is constant and holds nothing of a user: Anthropic keeps a schema for up to 24 hours apart from
the content. It only gives the form. Structured outputs know no bounds of a number, an answer that
was refused or cut off can break the schema, and the case of a text value is not certain
(platform.claude.com/docs/en/build-with-claude/structured-outputs, read on 2026-12-16), so
`modules/proposals/llm` reads every entry again and the rules judge it.
"""

from pydantic import BaseModel, ConfigDict


def _change(kind: str, values: dict[str, object]) -> dict[str, object]:
    """One kind of change at a place, every field required. A list of one value, not `const`: the
    SDK's own converter (`anthropic.transform_schema`) does not keep a `const`."""
    properties: dict[str, object] = {
        "type": {"type": "string", "enum": [kind]},
        "day": {"type": "integer"},
        "place": {"type": "integer"},
        **values,
    }
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


DRAFT_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "changes": {
            "type": "array",
            "items": {
                "anyOf": [
                    _change("sets", {"sets": {"type": "integer", "enum": [1, 2, 3, 4, 5]}}),
                    _change(
                        "reps", {"rep_min": {"type": "integer"}, "rep_max": {"type": "integer"}}
                    ),
                    _change(
                        "rest",
                        {
                            "rest_seconds": {
                                "type": "integer",
                                "enum": [60, 75, 90, 105, 120, 135, 150, 165, 180],
                            }
                        },
                    ),
                    _change("swap", {"exercise_id": {"type": "integer"}}),
                ]
            },
        }
    },
    "required": ["changes"],
    "additionalProperties": False,
}


class DraftAnswer(BaseModel):
    """An answer as a whole: a list. What is in it is read one by one, so that an entry of another
    form does not cost the others."""

    model_config = ConfigDict(strict=True, extra="forbid")

    changes: list[object]
