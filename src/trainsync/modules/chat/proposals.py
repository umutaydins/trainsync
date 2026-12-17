"""The buttons under a proposal of the weekly review (P9.9, ADR 0048): a press approves all of it
or rejects it through `/v1/proposals`, as the user the chat is linked to at that moment (the
dispatcher asks anew for each press).

The bot decides nothing. The API decides a proposal once and refuses the rest, and every refusal has
its sentence here: what is true by now. So a double tap, a redelivered update and a press after a
decision on the web change nothing and still get an answer.

A press of "explain" is answered at once, and the text comes later: the API asks a language model
for it, which takes up to 25 seconds and costs money. A key in Redis per user and proposal keeps a
second press from asking again while a text is under way or was sent.
"""

import re
from functools import partial

from trainsync.core.logging import get_logger
from trainsync.modules.chat.common import Incoming, Press, PressResult, Reply, Send, StateStore
from trainsync.modules.chat.proposal_messages import APPROVE, EXPLAIN, PREFIX, REJECT, is_calm
from trainsync.modules.chat.read_api import (
    HTTP_BAD_REQUEST,
    HTTP_NOT_FOUND,
    HTTP_UNPROCESSABLE,
    ReadApi,
    ReadApiError,
)
from trainsync.modules.coach.mode import CURRENT_USER
from trainsync.modules.coach.packs import Key, Messages, NeutralKey
from trainsync.modules.proposals.approval import DECIDED, STALE
from trainsync.modules.proposals.llm.refusals import (
    DAILY_LIMIT,
    LLM_DISABLED,
    LLM_NO_ANSWER,
    LLM_TIMEOUT,
    LLM_UNAVAILABLE,
)
from trainsync.modules.proposals.models import ProposalKind, ProposalStatus
from trainsync.modules.proposals.nutrition.changes import (
    KcalTargetChanged,
    ProteinTargetChanged,
)
from trainsync.modules.proposals.schemas import ProposalOut

log = get_logger(__name__)

# An id of at most 18 digits fits the column; a longer one is no button of ours.
PRESSED = re.compile(rf"{PREFIX}:([0-9]{{1,18}}):([{APPROVE}{REJECT}{EXPLAIN}])")

# How long an explanation's key stands: longer than its call takes, and, once the text was sent,
# longer than its proposal can wait.
ASKED_FOR_S = 60
EXPLAINED_FOR_S = 8 * 24 * 3600
EXPLAINED = "explained"
# Why there is none, by the code of the API's refusal.
NOT_EXPLAINED = {
    DAILY_LIMIT: NeutralKey.EXPLAIN_LIMIT,
    LLM_TIMEOUT: NeutralKey.EXPLAIN_TIMEOUT,
    LLM_UNAVAILABLE: NeutralKey.EXPLAIN_UNAVAILABLE,
    LLM_NO_ANSWER: NeutralKey.EXPLAIN_NO_ANSWER,
    LLM_DISABLED: NeutralKey.EXPLAIN_OFF,
}


class ProposalFeature:
    """Approve, reject and explain. The message and its buttons come from the worker."""

    commands: frozenset[str] = frozenset()

    def __init__(self, api: ReadApi, store: StateStore, msg: Messages) -> None:
        self._api = api
        self._store = store
        self._msg = msg

    async def command(self, incoming: Incoming, command: str, args: list[str]) -> Reply:
        raise NotImplementedError("no commands")  # pragma: no cover - `commands` is empty

    async def text(self, incoming: Incoming) -> Reply | None:
        return None

    async def press(self, press: Press) -> PressResult | None:
        """After yes or no the buttons stay only when the API cannot be reached (`ReadApiError`):
        the first press may have gone through, and then the second one hears so."""
        found = PRESSED.fullmatch(press.data)
        if found is None:
            return None
        proposal_id, action = int(found[1]), found[2]
        if action == EXPLAIN:
            return await self._ask(proposal_id)
        result, outcome = await self._decide(proposal_id, action)
        _log(proposal_id, outcome)
        return result

    async def _ask(self, proposal_id: int) -> PressResult:
        """The buttons stay: the proposal still waits for its answer."""
        key = f"bot:explained:{CURRENT_USER.get()}:{proposal_id}"
        if not await self._store.claim(key, "asked", ASKED_FOR_S):
            return PressResult(toast=self._msg.neutral(NeutralKey.EXPLAIN_ONCE))
        return PressResult(
            toast=self._msg.neutral(NeutralKey.EXPLAIN_ASKED),
            later=partial(self._explain, proposal_id, key),
        )

    async def _explain(self, proposal_id: int, key: str, send: Send) -> None:
        """One call of the API, then its text or the sentence of its refusal. Whatever happens, the
        key goes when no text was sent, so that the user can ask again: also at the end of the
        process, and before a sentence that says so."""
        sent = False
        try:
            reply, outcome = await self._explanation(proposal_id)
            if outcome == EXPLAINED:
                sent = await send(reply)
        finally:
            if sent:
                await self._store.set(key, EXPLAINED, EXPLAINED_FOR_S)
            else:
                await self._store.delete(key)
        if outcome != EXPLAINED:
            _log(proposal_id, outcome)
            await send(reply)
        elif sent:  # if not, the dispatcher has logged why
            _log(proposal_id, outcome)

    async def _explanation(self, proposal_id: int) -> tuple[Reply, str]:
        try:
            answer = await self._api.explain_proposal(proposal_id)
        except ReadApiError as exc:
            if exc.code is not None and exc.code in NOT_EXPLAINED:
                return self._calm(NOT_EXPLAINED[exc.code]), exc.code
            if exc.status == HTTP_NOT_FOUND:  # another user's answers as one that is gone
                return self._calm(NeutralKey.PROPOSAL_GONE), "gone"
            raise
        return self._calm(NeutralKey.EXPLAIN_TEXT, text=answer.text), EXPLAINED

    async def _decide(self, proposal_id: int, action: str) -> tuple[PressResult, str]:
        approving = action == APPROVE
        try:
            if approving:
                answer = await self._api.approve_proposal(proposal_id)
            else:
                answer = await self._api.reject_proposal(proposal_id)
        except ReadApiError as exc:
            if exc.code != DECIDED:
                return self._refused(exc)
        else:
            reply = Reply(self._done(answer, approving), plain=is_calm(answer))
            return PressResult(reply=reply, accepted=True), answer.status.value
        try:
            decided = await self._api.proposal(proposal_id)
        except ReadApiError as exc:  # it went between the two calls, or the API did
            return self._refused(exc)
        return self._was(decided.status, approving), "decided"

    def _done(self, proposal: ProposalOut, approved: bool) -> str:
        """The decision went through."""
        if proposal.kind is not ProposalKind.NUTRITION:
            return self._msg(Key.PROPOSAL_APPROVED if approved else Key.PROPOSAL_REJECTED)
        if not approved:
            return self._msg.neutral(NeutralKey.TARGETS_REJECTED)
        return self._msg.neutral(NeutralKey.TARGETS_APPROVED, targets=self._targets(proposal))

    def _targets(self, proposal: ProposalOut) -> str:
        """The new ones alone: a proposal of calories says nothing of a protein target."""
        values: list[str] = []
        for proposed in proposal.changes:
            match proposed.change:
                case KcalTargetChanged() as change:
                    values.append(f"{change.after} kcal")
                case ProteinTargetChanged() as change:
                    value = f"{change.after} g"
                    values.append(self._msg.neutral(NeutralKey.TARGETS_PROTEIN_VALUE, value=value))
                case _:  # a nutrition proposal has no other change
                    continue
        return ", ".join(values)

    def _was(self, status: ProposalStatus, approving: bool) -> PressResult:
        """It was decided before this press: what it is now. A toast where that is what was pressed
        (a double tap, a redelivered update), else a message, which stays in the chat."""
        match status:
            case ProposalStatus.APPROVED:
                text, as_pressed = NeutralKey.PROPOSAL_WAS_APPROVED, approving
            case ProposalStatus.REJECTED:
                text, as_pressed = NeutralKey.PROPOSAL_WAS_REJECTED, not approving
            case _:  # one with these buttons ends in no other status
                text, as_pressed = NeutralKey.PROPOSAL_EXPIRED, False
        if as_pressed:
            return PressResult(toast=self._msg.neutral(text), accepted=True)
        return self._over(text)

    def _refused(self, exc: ReadApiError) -> tuple[PressResult, str]:
        if exc.status == HTTP_NOT_FOUND:  # another user's answers as one that is gone
            return self._over(NeutralKey.PROPOSAL_GONE), "gone"
        if exc.code == STALE:
            return self._over(NeutralKey.PROPOSAL_STALE), "stale"
        if exc.status in (HTTP_BAD_REQUEST, HTTP_UNPROCESSABLE):  # only an approval can get one
            return self._over(NeutralKey.PROPOSAL_NO_FIT), "no_fit"
        raise exc

    def _over(self, key: NeutralKey) -> PressResult:
        return PressResult(reply=self._calm(key), accepted=True)

    def _calm(self, key: NeutralKey, **fields: str) -> Reply:
        """No opener above it, whatever the tone."""
        return Reply(self._msg.neutral(key, **fields), plain=True)


def _log(proposal_id: int, outcome: str) -> None:
    log.info("bot_proposal", user_id=CURRENT_USER.get(), proposal_id=proposal_id, outcome=outcome)
