"""P9.13 spec, item 2: what the template sync decides for a template that has no link yet
(ADR 0040, "Exercise links, in detail"). The map wins over the muscle rule (A8)."""

import pytest

from trainsync.integrations.hevy.models import ExerciseTemplate
from trainsync.modules.hevy.models import LinkOrigin
from trainsync.modules.hevy.templates import decide

# The map's templates (template id -> built-in exercise id), as the sync reads them.
BUILTIN_IDS = {"79D0BB3A": 20, "F8A0FCCA": 31}
CUSTOM_ID = "4b2e8f10-6c3d-4a1b-9e7f-2d5c8a0b3e61"


def _template(
    template_id: str, primary: str | None, *, is_custom: bool = False, equipment: str = "barbell"
) -> ExerciseTemplate:
    return ExerciseTemplate(
        id=template_id,
        title="A template",
        type="weight_reps",
        primary_muscle_group=primary,
        secondary_muscle_groups=["triceps"],
        equipment=equipment,
        is_custom=is_custom,
    )


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        (_template("79D0BB3A", "chest"), LinkOrigin.BUILTIN),
        (_template("F8A0FCCA", "full_body", equipment="kettlebell"), LinkOrigin.BUILTIN),
        (_template("AC1BB830", "cardio", equipment="none"), LinkOrigin.UNTRACKED),
        (_template("0000AAAA", None), LinkOrigin.UNTRACKED),
        (_template(CUSTOM_ID, "shoulders", is_custom=True), LinkOrigin.CREATED),
        (_template(CUSTOM_ID, "cardio", is_custom=True), LinkOrigin.UNTRACKED),
        (_template("2C37EC5E", "lats", equipment="machine"), LinkOrigin.PENDING),
    ],
    ids=[
        "in the map",
        "the map beats the muscle rule",
        "no counterpart",
        "no primary muscle",
        "own template",
        "own template without a counterpart",
        "built-in not in the map",
    ],
)
def test_decide(template: ExerciseTemplate, expected: LinkOrigin) -> None:
    assert decide(template, BUILTIN_IDS) is expected
