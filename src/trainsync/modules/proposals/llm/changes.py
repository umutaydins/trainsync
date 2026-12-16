"""The changes a model may ask for, as its answer holds them (P9.7, ADR 0047).

Each names a place of the program, its day and the exercise's place in the day from 0, and the one
new value; what stood there before is the program's to say. The schema that binds the answer
(`integrations/anthropic/draft_schema.py`) does not hold for certain, so every entry is read again
here, one by one: an entry of another form is `None` and costs the others nothing.
"""

from collections.abc import Sequence
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError


class _AtPlace(BaseModel):
    # Strict: a `"4"`, a `4.0` and a `true` are no numbers of sets.
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    day: int
    place: int


class SetsAsked(_AtPlace):
    type: Literal["sets"]
    sets: int


class RepsAsked(_AtPlace):
    type: Literal["reps"]
    rep_min: int
    rep_max: int


class RestAsked(_AtPlace):
    type: Literal["rest"]
    rest_seconds: int


class SwapAsked(_AtPlace):
    type: Literal["swap"]
    exercise_id: int


Asked = SetsAsked | RepsAsked | RestAsked | SwapAsked
_ASKED: TypeAdapter[Asked] = TypeAdapter(Annotated[Asked, Field(discriminator="type")])


def read(entries: Sequence[object]) -> list[Asked | None]:
    """Every entry in the answer's order; None for one that is none of the four kinds."""
    return [_read(entry) for entry in entries]


def _read(entry: object) -> Asked | None:
    if isinstance(entry, dict) and isinstance(kind := entry.get("type"), str):
        entry = {**entry, "type": kind.lower()}  # structured outputs do not promise its case
    try:
        return _ASKED.validate_python(entry)
    except ValidationError:
        return None
