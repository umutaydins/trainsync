"""The weekly reviews' proposals, each as one chat message (P9.9, ADR 0048): an arq cron every 5
minutes that looks by itself, so no review queues anything and a lost job loses no message.

- For every user with a linked chat and the digests on (`stats_digest_enabled`): what the reviews
  of today or yesterday, in the user's zone, proposed for their active program or their targets and
  what they applied by themselves. So a message goes out at the next tick, waits for the end of the
  quiet hours like a digest, and never comes later than the day after the review.
- What was decided, expired or became stale before that is not announced and nothing is claimed for
  it. A draft is never announced: its user asked for it a moment ago.
- "Sent" is a claim in `notifications` (`proposal`, object id = the proposal's), committed before
  the send, released after a definite failure and kept after an unknown outcome, as in flow 6b. A
  worker that dies between the claim and the send loses the message; the proposal waits on the web.
- The user's chat is read again with the claim, right before the send: it can have been unlinked, or
  linked to somebody else, since the tick began. Who has none by then gets nothing, and nothing
  stays claimed.
- An error in one message holds back no other one, neither another user's nor the same user's.
"""

from datetime import datetime, timedelta
from typing import Any

from arq.cron import cron

from trainsync.core.logging import get_logger
from trainsync.core.metrics import NOTIFICATIONS
from trainsync.integrations.telegram.client import (
    TelegramApi,
    TelegramDeliveryUnknownError,
    TelegramError,
    TelegramRetryAfterError,
    TelegramUnavailableError,
)
from trainsync.modules.auth.models import UserRole
from trainsync.modules.auth.service import Principal
from trainsync.modules.chat.proposal_messages import proposal_message
from trainsync.modules.coach.context import using_context
from trainsync.modules.coach.schedule import is_quiet
from trainsync.modules.notifications.digest import CRON_MINUTES, DIGEST_CTX_KEY, DigestDeps
from trainsync.modules.notifications.models import NotificationKind
from trainsync.modules.notifications.recipients import Recipient, linked_chat, recipients
from trainsync.modules.notifications.repository import NotificationRepository
from trainsync.modules.proposals.models import Proposal
from trainsync.modules.proposals.repository import ProposalRepository
from trainsync.modules.proposals.router import answers
from trainsync.modules.proposals.schemas import ProposalOut
from trainsync.modules.stats.periods import local_today

log = get_logger(__name__)

# A proposal is announced on the day of its review and on the next one.
ANNOUNCED_FOR = timedelta(days=1)


async def run_proposals(deps: DigestDeps) -> dict[int, list[str]]:
    """One tick for every linked user: user id → the outcome of each proposal that waits to be
    announced."""
    if deps.telegram is None:
        return {}
    outcomes: dict[int, list[str]] = {}
    for who in await recipients(deps.sessionmaker, deps.settings):
        try:
            with using_context(who.context()):
                outcomes[who.user_id] = await proposals_for(deps, deps.telegram, who)
        except Exception as exc:
            outcomes[who.user_id] = [_error(exc, user_id=who.user_id)]
    return outcomes


async def proposals_for(deps: DigestDeps, telegram: TelegramApi, who: Recipient) -> list[str]:
    """Outcomes: disabled / quiet / duplicate / unlinked / sent / unknown / failed / error."""
    if not who.settings.stats_digest_enabled:
        return ["disabled"]
    now = deps.clock()
    outcomes: list[str] = []
    for row in await _waiting(deps, who, now):
        # Each on its own, from the read on: a program's proposal that cannot be shown would else
        # keep the targets of the same evening away until they are too old.
        try:
            proposal = await _answer(deps, who, row, now)
            if proposal.stale:
                continue
            if is_quiet(now, who.settings.quiet_window, who.settings.zone):
                outcomes.append(_count("quiet"))
            else:
                outcomes.append(await _announce(deps, telegram, who, proposal, now))
        except Exception as exc:
            outcomes.append(_error(exc, user_id=who.user_id, proposal_id=row.id))
    return outcomes


async def _waiting(deps: DigestDeps, who: Recipient, now: datetime) -> list[Proposal]:
    """What was not announced yet, also what is stale."""
    first = local_today(now, who.settings.zone) - ANNOUNCED_FOR
    async with deps.sessionmaker() as session:
        notes = NotificationRepository(session, who.user_id)
        return [
            row
            for row in await ProposalRepository(session, who.user_id).to_announce(first)
            if await notes.sent_at(NotificationKind.PROPOSAL, row.id) is None
        ]


async def _answer(deps: DigestDeps, who: Recipient, row: Proposal, now: datetime) -> ProposalOut:
    """As the API would answer it now."""
    principal = Principal(who.user_id, UserRole.USER, who.settings.timezone)
    async with deps.sessionmaker() as session:
        (proposal,) = await answers(session, principal, [row], now)
    return proposal


async def _announce(
    deps: DigestDeps, telegram: TelegramApi, who: Recipient, proposal: ProposalOut, now: datetime
) -> str:
    settings = deps.settings
    # Whether there is a key too only the API knows: without one it answers that they are off.
    explain = settings.proposals_llm_enabled
    reply = proposal_message(proposal, deps.msg, settings.dashboard_public_url, explain=explain)
    text = reply.text
    if deps.voice is not None and not reply.plain:
        text = await deps.voice.decorate(text)
    async with deps.sessionmaker.begin() as session:
        notes = NotificationRepository(session, who.user_id)
        if not await notes.claim(NotificationKind.PROPOSAL, proposal.id, now):
            return _count("duplicate")
        chat_id = await linked_chat(session, who.user_id)
        if chat_id is None:
            await notes.release(NotificationKind.PROPOSAL, proposal.id)
            return _count("unlinked")
    fields = {"user_id": who.user_id, "proposal_id": proposal.id}
    try:
        await telegram.send_message(chat_id, text, reply.keyboard)
    except TelegramDeliveryUnknownError as exc:
        log.warning("proposal_delivery_unknown", **fields, error=str(exc))
        return _count("unknown")  # keep the claim: better no message than two
    except (TelegramError, TelegramRetryAfterError, TelegramUnavailableError) as exc:
        async with deps.sessionmaker.begin() as session:
            await NotificationRepository(session, who.user_id).release(
                NotificationKind.PROPOSAL, proposal.id
            )
        log.warning("proposal_send_failed", **fields, error=str(exc))
        return _count("failed")  # the next tick tries again
    log.info("proposal_sent", **fields, kind=proposal.kind.value)
    return _count("sent")


def _error(exc: Exception, **ids: int) -> str:
    """The type of the error alone: a database error's text holds the statement's values."""
    log.error("proposal_message_failed", **ids, error=type(exc).__name__)
    return "error"


def _count(outcome: str) -> str:
    NOTIFICATIONS.labels("telegram", f"proposal_{outcome}").inc()
    return outcome


async def proposal_tick(ctx: dict[str, Any]) -> dict[int, list[str]]:
    deps: DigestDeps = ctx[DIGEST_CTX_KEY]
    return await run_proposals(deps)


proposals_cron = cron(proposal_tick, name="proposal_tick", minute=CRON_MINUTES, run_at_startup=True)
