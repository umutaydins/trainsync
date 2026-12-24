"""What the two routes of the language model answer instead of a draft or an explanation (P9.7,
ADR 0047)."""

from fastapi import HTTPException, status

from trainsync.integrations.anthropic.structured import Outcome

LLM_DISABLED = "llm_disabled"
PROPOSAL_PENDING = "proposal_pending"
PROGRAM_CHANGED = "program_changed"
MENTIONS_PAIN = "mentions_pain"
MENTIONS_DISTRESS = "mentions_distress"
DAILY_LIMIT = "llm_daily_limit"
LLM_UNAVAILABLE = "llm_unavailable"
LLM_TIMEOUT = "llm_timeout"
LLM_NO_ANSWER = "llm_no_answer"

_FAILED = {Outcome.UNAVAILABLE: LLM_UNAVAILABLE, Outcome.TIMEOUT: LLM_TIMEOUT}


def no_answer(outcome: Outcome) -> HTTPException:
    """For a call that gave nothing to use: the provider's fault, or an answer that was refused, cut
    off or not readable."""
    return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _FAILED.get(outcome, LLM_NO_ANSWER))
