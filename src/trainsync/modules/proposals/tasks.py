"""The weekly review's worker job and its cron (P9.5, ADR 0045).

The worker's `startup` puts a `ProposalDeps` under `PROPOSALS_CTX_KEY` in arq's ctx.
"""

from dataclasses import dataclass
from datetime import UTC, date, timedelta
from typing import Any

from arq import Retry, cron
from arq.worker import func
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.clock import Clock
from trainsync.core.jobs import JobQueue
from trainsync.core.logging import get_logger, job_log_context
from trainsync.core.settings import Settings
from trainsync.modules.proposals.review import ProgramMovedError, reviews_due, run_review
from trainsync.modules.training.routes.workout_common import queue_routine_push

log = get_logger(__name__)

PROPOSALS_CTX_KEY = "trainsync_proposals"
# A run that finds the program changed goes again after this long, as a try.
RERUN_DEFER = timedelta(seconds=5)
REVIEW_MAX_TRIES = 3


@dataclass(frozen=True, slots=True)
class ProposalDeps:
    sessionmaker: async_sessionmaker[AsyncSession]
    settings: Settings
    clock: Clock
    queue: JobQueue


def proposal_deps(ctx: dict[str, Any]) -> ProposalDeps:
    deps: ProposalDeps = ctx[PROPOSALS_CTX_KEY]
    return deps


async def review_program(ctx: dict[str, Any], user_id: int, review_date: date) -> str:
    """Review the user's active program as of `review_date`, the Sunday the cron queued the job
    for: a run after midnight still reviews that one. Job id `proposals-review:{user_id}`.

    Outcome: proposed (changes wait for the user; minor ones may be applied beside them) / applied
    (every change was minor, and the user lets the review apply those) / nothing (no rule fired)
    / already_reviewed (the program has a proposal of this Sunday) / no_program (none is active;
    what waited has expired) / no_user (the account was deleted: nothing is written). Deferred
    through arq's `Retry` when the program changed during the run."""
    deps = proposal_deps(ctx)
    with job_log_context(ctx, "review_program", user_id=user_id):
        try:
            done = await run_review(
                deps.sessionmaker, deps.settings, user_id, review_date, deps.clock()
            )
        except ProgramMovedError:
            log.info("program_review_rerun", user_id=user_id)
            raise Retry(defer=RERUN_DEFER) from None
        log.info(
            "program_review",
            user_id=user_id,
            program_id=done.program_id,
            review_date=review_date.isoformat(),
            outcome=done.outcome,
            proposal_id=done.proposal_id,
            rules=list(done.rules),
            pending_changes=done.pending_changes,
            applied_changes=done.applied_changes,
            applied_version=done.applied_version,
            expired=done.expired,
        )
        # After the commit: a new version of the active program changes its routines (P9.17).
        if done.applied_version is not None:
            await queue_routine_push(deps.queue, deps.settings, user_id)
        return done.outcome


# No kept result: arq refuses a job id while its result is kept, and the next hour's run must be
# able to queue the review again. A try that raises anything but `Retry` ends the job; that next
# run is its retry, and reviews nothing a second time.
review_program_job = func(
    review_program, name="review_program", max_tries=REVIEW_MAX_TRIES, keep_result=0
)


async def schedule_program_reviews(ctx: dict[str, Any]) -> int:
    """Hourly at minute 37: queue the review of every user whose local time is Sunday 20:00 or
    later, each with that Sunday, as a job of its own, so a slow or failing one holds up no other.
    Each user has four such runs in an evening. Answers how many jobs were queued; a user whose
    review is still queued or running counts as none."""
    deps = proposal_deps(ctx)
    with job_log_context(ctx, "schedule_program_reviews"):
        now = deps.clock()
        queued = 0
        for user_id, sunday in await reviews_due(deps.sessionmaker, now):
            queued += await deps.queue.enqueue_program_review(user_id, sunday)
        log.info("program_reviews_scheduled", hour=now.astimezone(UTC).hour, users=queued)
        return queued


# Minute 37 is no multiple of five and none of the Hevy crons' 23, 41 and 53.
program_reviews_cron = cron(
    schedule_program_reviews, name="schedule_program_reviews", minute={37}, run_at_startup=False
)
