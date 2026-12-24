"""The worker's jobs of the imports of Apple Health exports (P9.3, ADR 0050): the read of one
import (`import_job.py`), queued by the piece that completes its file and again by the sweep, and
the sweep (`import_sweep.py`), a cron every ten minutes.

The worker's `startup` puts a `HealthImportDeps` under `HEALTH_IMPORT_CTX_KEY` in arq's ctx.
"""

from datetime import timedelta
from typing import Any, Final

from arq import Retry, cron
from arq.worker import func

from trainsync.core.logging import get_logger, job_log_context
from trainsync.core.metrics import HEALTH_IMPORT_RUNS
from trainsync.modules.apple_health.import_job import (
    HealthImportDeps,
    ImportInterruptedError,
    run_read,
)
from trainsync.modules.apple_health.import_sweep import sweep

log = get_logger(__name__)

HEALTH_IMPORT_CTX_KEY: Final = "trainsync_health_import"
# The read's own timeout, so that a later change of the worker's default does not cut it: the
# bounds allow about four minutes of reading and writing (`docs/log/P9.3-brief.md`, Plan, Q4).
READ_TIMEOUT_S: Final = 1800
# arq's tries: more than the claims that fail an import, so that the claim, which writes a state,
# decides first (`MAX_READS`, Plan, Q5).
READ_MAX_TRIES: Final = 5
# A fault of the database or the disk: the read is tried again this much later.
RETRY_DEFER: Final = timedelta(minutes=1)


def health_import_deps(ctx: dict[str, Any]) -> HealthImportDeps:
    deps: HealthImportDeps = ctx[HEALTH_IMPORT_CTX_KEY]
    return deps


async def health_import_read(ctx: dict[str, Any], import_id: int) -> str:
    """Read the file of an import whose upload has ended, and write what it holds. Job id
    `health_import:{import_id}`. Outcome: done / failed / stopped_too_often / ended / gone /
    not_queued (`import_job.run_read`); deferred through arq's `Retry` after a fault of the
    database or the disk, and the next run reads the file again from its start."""
    deps = health_import_deps(ctx)
    with job_log_context(ctx, "health_import_read", import_id=import_id):
        try:
            outcome = await run_read(deps, import_id)
        except ImportInterruptedError as interrupted:
            HEALTH_IMPORT_RUNS.labels("interrupted").inc()
            log.error(
                "health_import_interrupted",
                user_id=interrupted.user_id,
                import_id=import_id,
                attempt=interrupted.attempt,
                error=interrupted.error,
            )
            raise Retry(defer=RETRY_DEFER) from None
        HEALTH_IMPORT_RUNS.labels(outcome).inc()
        return outcome


# No kept result: arq refuses a job id while its result is kept, and the sweep queues an import
# that still waits under the same id (lessons, P9.12).
health_import_read_job = func(
    health_import_read,
    name="health_import_read",
    timeout=READ_TIMEOUT_S,
    max_tries=READ_MAX_TRIES,
    keep_result=0,
)


async def health_import_sweep(ctx: dict[str, Any]) -> dict[str, int]:
    """Every ten minutes: what ran out, stopped, waits, ended long ago or lies on the disk for no
    import (`import_sweep.py`). Answers how many of each."""
    deps = health_import_deps(ctx)
    with job_log_context(ctx, "health_import_sweep"):
        swept = await sweep(deps)
        return {
            "expired": swept.expired,
            "failed": swept.failed,
            "requeued": swept.requeued,
            "deleted": swept.deleted,
            "removed": swept.removed,
        }


SWEEP_MINUTES: Final = {3, 13, 23, 33, 43, 53}
health_import_sweep_cron = cron(
    health_import_sweep, name="health_import_sweep", minute=SWEEP_MINUTES, run_at_startup=False
)
