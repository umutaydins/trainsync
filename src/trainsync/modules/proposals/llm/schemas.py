"""Requests and answers of the drafts and the explanations (P9.7, ADR 0047)."""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from trainsync.core.settings import BotLang
from trainsync.modules.proposals.changes import LLM_DRAFT_EXAMPLE
from trainsync.modules.proposals.schemas import ROW_EXAMPLE, ProposalOut

MAX_WISH_LENGTH = 300

# The four kinds of change the model may ask for; the entries of a proposal are the code's.
DraftKind = Literal["sets", "reps", "rest", "swap"]

# Why a change the model asked for is left out, in the order the rules look at it (section 4.3 of
# docs/log/P9.7-brief.md has the source of each bound).
LeftOutCode = Literal[
    "unreadable",
    "unknown_place",
    "planned_twice",
    "changed_already",
    "draft_full",
    "no_change",
    "sets_out_of_range",
    "weekly_sets_above",
    "weekly_sets_below",
    "weekly_rise",
    "held_back",
    "reps_out_of_range",
    "no_recent_session",
    "rest_out_of_range",
    "exercise_not_offered",
]

DRAFT_IN_EXAMPLE: dict[str, Any] = {
    "request": "Thursday has to be shorter, and I would like more for my back."
}
LEFT_OUT_EXAMPLE: dict[str, Any] = {
    "type": "sets",
    "day_index": 2,
    "position": 0,
    "exercise_name": "Bench Press",
    "code": "weekly_sets_below",
}
# One of the two changes the model asked for stood: a set more of barbell rows.
DRAFT_EXAMPLE: dict[str, Any] = {
    "proposal": {
        "id": 14,
        "kind": "program",
        "program_id": 3,
        "base_version": 4,
        "source": "llm",
        "status": "pending",
        "review_date": "2026-12-16",
        "created_at": "2026-12-16T18:20:11Z",
        "stale": False,
        "changes": [
            {
                "index": 0,
                "change": {
                    "type": "sets_changed",
                    "day_index": 1,
                    "position": 1,
                    "exercise_id": 32,
                    "before": 3,
                    "after": 4,
                },
                "reason": 0,
                "minor": False,
                "applied": False,
            }
        ],
        "reasons": [LLM_DRAFT_EXAMPLE],
        "exercises": [ROW_EXAMPLE],
    },
    "left_out": [LEFT_OUT_EXAMPLE],
}
# Of the proposal with the id 12 in `proposals/schemas.py`.
EXPLANATION_EXAMPLE: dict[str, Any] = {
    "text": (
        "Bench Press stayed at 80 kg for 3 sessions without more reps. The proposal goes to "
        "4 sets of 8 at 72.5 kg, so that the next sessions can add reps again."
    ),
    "lang": "en",
    "source": "llm",
}


class DraftIn(BaseModel):
    # A misspelt field is refused: ignored, the wish would be missing without a word.
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [DRAFT_IN_EXAMPLE]})

    # Stripped first: a wish of only spaces is no wish, and would cost a request.
    request: Annotated[
        str,
        StringConstraints(strip_whitespace=True),
        Field(
            min_length=1,
            max_length=MAX_WISH_LENGTH,
            description="What you want changed, in your own words. This text is sent to Anthropic, "
            "an AI provider",
        ),
    ]


class LeftOutChange(BaseModel):
    """A change the model asked for that is not in the proposal. It holds no words of the model."""

    model_config = ConfigDict(json_schema_extra={"examples": [LEFT_OUT_EXAMPLE]})

    type: DraftKind | None = Field(
        default=None,
        description="What it changes: the `sets`, the `reps` (the range), the `rest`, or the "
        "exercise (`swap`); null for `unreadable`",
    )
    day_index: int | None = Field(
        default=None,
        description="The day's place in the program, from 0; null for `unreadable` and "
        "`unknown_place`",
    )
    position: int | None = Field(
        default=None,
        description="The exercise's place in the day, from 0; null where `day_index` is",
    )
    exercise_name: str | None = Field(
        default=None, description="The exercise planned there; null where `day_index` is"
    )
    code: LeftOutCode = Field(
        description="Why (ADR 0047). `unreadable`: none of the four kinds; `unknown_place`: the "
        "program has no such day or place; `planned_twice`: the day plans the exercise twice; "
        "`changed_already`: the draft changes the same there already, or a swap would stand beside "
        "another change; `draft_full`: the draft changes 8 places already; `no_change`: the "
        "program has that value; `sets_out_of_range`: not 1 to 5 sets; `weekly_sets_above`: the "
        "muscle would have more than 24 planned sets a week; `weekly_sets_below`: a cut would "
        "leave it under 6; `weekly_rise`: more than 2 sets a week above what was planned for the "
        "muscle seven days ago; `held_back`: more sets while the rules of the weekly review hold "
        "them back; `reps_out_of_range`: the range starts under 3 reps, ends above the highest "
        "for the goal and the exercise, is the wrong way round, or its ends are less than 3 or "
        "more than 5 reps apart; `no_recent_session`: a higher range at a place that has a start "
        "weight, without a session there in the last 28 days to take the new weight from; "
        "`rest_out_of_range`: not 60 to 180 seconds in steps of 15; `exercise_not_offered`: not a "
        "built-in exercise for the same muscle and in the same role, with equipment the program "
        "uses or none, that no day plans; also for a swap of an exercise of your own"
    )


class DraftOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [DRAFT_EXAMPLE]})

    proposal: ProposalOut | None = Field(
        default=None,
        description="The new pending proposal with every change that stood; null when none did, "
        "and then nothing was stored",
    )
    left_out: list[LeftOutChange] = Field(
        description="The changes the model asked for that the rules took out, in its order. Only "
        "this answer names them"
    )


class ExplanationOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [EXPLANATION_EXAMPLE]})

    text: str
    lang: BotLang = Field(description="The language of `text`: the `lang` of `/v1/me/settings`")
    source: Literal["llm", "rules"] = Field(
        description="Who wrote `text`: `llm`, the language model; `rules`, a fixed text with the "
        "numbers of the proposal's reasons, as for every proposal of `kind` `nutrition`"
    )
