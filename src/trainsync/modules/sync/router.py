"""`GET /v1/sync/status`: how fresh and healthy syncing is."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from trainsync.core.deps import ClockDep, RedisDep, SessionmakerDep, SettingsDep
from trainsync.core.errors import UNAUTHORIZED
from trainsync.integrations.hevy.budget import BudgetUsage, HevyBudget
from trainsync.integrations.hevy.client import HEVY_BREAKER_KEY_PREFIX
from trainsync.integrations.strava.breaker import BreakerState
from trainsync.integrations.strava.breaker_status import (
    BreakerReport,
    overall_state,
    read_breakers,
)
from trainsync.integrations.strava.budget import RateBudget
from trainsync.modules.activities.reads import ReadRepository
from trainsync.modules.auth.dependencies import CurrentUser
from trainsync.modules.hevy.models import HevyStatus, SkipReason
from trainsync.modules.sync.errors import SyncErrorCode, error_code
from trainsync.modules.sync.models import SyncKind, SyncRun
from trainsync.modules.sync.status_repository import HevyState, SyncStatusRepository

router = APIRouter(prefix="/v1/sync", tags=["sync"])

RUN_EXAMPLE: dict[str, Any] = {
    "id": 7,
    "status": "paused",
    "pages": 3,
    "upserted": 597,
    "error_code": None,
    "error": None,
    "started_at": "2026-10-18T09:00:00Z",
    "updated_at": "2026-10-18T09:02:10Z",
    "finished_at": "2026-10-18T09:02:10Z",
}
# FastAPI leaves null values out of the API document, so this example has none.
HEVY_SYNC_EXAMPLE: dict[str, Any] = {
    "status": "invalid",
    "last_error": "invalid_key",
    "first_import": {
        "started_at": "2026-12-09T08:00:02Z",
        "finished_at": "2026-12-09T08:04:30Z",
        "pages_read": 45,
        "page_count": 45,
    },
    "last_synced_at": "2026-12-10T09:15:04Z",
    "events_since": "2026-12-10T09:15:00Z",
    "workouts": 448,
    "skipped_sets": {"not_projected_type": 212, "untracked": 9, "no_link": 3},
    "budget": {
        "used_ratio": 0.42,
        "window_start": "2026-12-10T09:15:00Z",
        "blocked_until": "2026-12-10T09:20:00Z",
    },
    "circuit": {"state": "closed", "processes": []},
}


class RunOut(BaseModel):
    id: int
    status: str
    pages: int
    upserted: int
    error_code: SyncErrorCode | None = Field(
        description="Why the run failed, for a translated message; null without an error"
    )
    error: str | None = Field(description="The technical error text; only the owner sees it")
    started_at: datetime
    updated_at: datetime
    finished_at: datetime | None

    @classmethod
    def from_row(cls, run: SyncRun | None, *, detail: bool) -> "RunOut | None":
        if run is None:
            return None
        return cls(
            id=run.id,
            status=run.status,
            pages=run.pages,
            upserted=run.upserted,
            error_code=error_code(run.error),
            error=run.error if detail else None,
            started_at=run.started_at,
            updated_at=run.updated_at,
            finished_at=run.finished_at,
        )


class AthleteSync(BaseModel):
    athlete_id: int
    strava_athlete_id: int
    backfill: RunOut | None
    incremental: RunOut | None


class WebhookStatusOut(BaseModel):
    last_received_at: datetime | None
    last_processed_at: datetime | None
    pending: int
    processing: int
    failed: int = Field(description="Failed, will be retried with backoff")
    dead_letters: int = Field(description="Failed 8 times; no longer retried")


class RateLimitOut(BaseModel):
    short_ratio: float = Field(description="Share of the 15-minute budget used")
    daily_ratio: float
    window_start: datetime
    blocked_until: datetime | None = Field(description="Set after a 429")


class BreakerProcess(BaseModel):
    process: str
    state: BreakerState
    retry_at: datetime | None
    changed_at: datetime


class CircuitOut(BaseModel):
    state: BreakerState = Field(description="Worst state across processes")
    processes: list[BreakerProcess]

    @classmethod
    def of(cls, reports: list[BreakerReport], now: datetime) -> "CircuitOut":
        return cls(
            state=overall_state(reports, now),
            processes=[
                BreakerProcess(
                    process=b.process,
                    state=b.effective_state(now),
                    retry_at=b.retry_at,
                    changed_at=b.changed_at,
                )
                for b in reports
            ],
        )


class HevyImportOut(BaseModel):
    """The first import of your Hevy history (P9.14)."""

    started_at: datetime | None = Field(description="When the first import started")
    finished_at: datetime | None = Field(description="When it finished; null while it runs")
    pages_read: int = Field(description="Events pages imported so far (10 workouts each)")
    page_count: int | None = Field(
        description="Pages Hevy had at the last page read; null before the first page"
    )


class HevyBudgetOut(BaseModel):
    """Hevy's request budget, shared by every user of this server (ADR 0040, "Budget")."""

    used_ratio: float = Field(description="Share of this 5-minute window used, by every user")
    window_start: datetime
    blocked_until: datetime | None = Field(
        description="Set after a 429 from Hevy: no call goes out until then"
    )

    @classmethod
    def of(cls, usage: BudgetUsage) -> "HevyBudgetOut":
        return cls(
            used_ratio=usage.used_ratio,
            window_start=usage.window_start,
            blocked_until=usage.closed_until,
        )


class HevySyncOut(BaseModel):
    """Your Hevy connection's import and sync (P9.14, ADR 0040)."""

    model_config = ConfigDict(json_schema_extra={"examples": [HEVY_SYNC_EXAMPLE]})

    status: HevyStatus = Field(
        description=(
            "`active`; `invalid` once Hevy refused the stored key (save a new one); "
            "`disconnecting` until the worker has removed your Hevy data"
        )
    )
    last_error: str | None = Field(description="A fixed code, such as `invalid_key`")
    first_import: HevyImportOut
    last_synced_at: datetime | None = Field(
        description="When the first import or the last incremental sync finished"
    )
    events_since: datetime | None = Field(
        description=(
            "The next incremental sync reads Hevy's changes from here, less the overlap; null "
            "until the first import finished"
        )
    )
    workouts: int = Field(description="Your Hevy workouts imported")
    skipped_sets: dict[SkipReason, int] = Field(
        description="Hevy sets not imported, summed over your Hevy workouts, by reason"
    )
    budget: HevyBudgetOut
    circuit: CircuitOut = Field(description="The Hevy client's breaker in every process")

    @classmethod
    def of(cls, state: HevyState, usage: BudgetUsage, circuit: CircuitOut) -> "HevySyncOut":
        connection = state.connection
        cursor = connection.backfill_cursor or {}
        return cls(
            status=HevyStatus(connection.status),
            last_error=connection.last_error,
            first_import=HevyImportOut(
                started_at=connection.backfill_started_at,
                finished_at=connection.backfill_finished_at,
                pages_read=int(cursor.get("page", 0)),
                page_count=int(cursor["page_count"]) if "page_count" in cursor else None,
            ),
            last_synced_at=connection.last_synced_at,
            events_since=connection.events_since,
            workouts=state.workouts,
            skipped_sets={SkipReason(k): v for k, v in state.skipped_sets.items()},
            budget=HevyBudgetOut.of(usage),
            circuit=circuit,
        )


class SyncStatusOut(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "athletes": [
                        {
                            "athlete_id": 1,
                            "strava_athlete_id": 134815,
                            "backfill": RUN_EXAMPLE,
                            "incremental": None,
                        }
                    ],
                    "webhooks": {
                        "last_received_at": "2026-10-18T09:20:00Z",
                        "last_processed_at": "2026-10-18T09:20:01Z",
                        "pending": 0,
                        "processing": 0,
                        "failed": 1,
                        "dead_letters": 0,
                    },
                    "rate_limit": {
                        "short_ratio": 0.82,
                        "daily_ratio": 0.31,
                        "window_start": "2026-10-18T09:00:00Z",
                        "blocked_until": None,
                    },
                    "circuit": {
                        "state": "open",
                        "processes": [
                            {
                                "process": "worker@host:41",
                                "state": "open",
                                "retry_at": "2026-10-18T09:21:30Z",
                                "changed_at": "2026-10-18T09:21:00Z",
                            }
                        ],
                    },
                    "last_synced_at": "2026-10-18T09:20:01Z",
                    "hevy": HEVY_SYNC_EXAMPLE,
                }
            ]
        }
    )

    athletes: list[AthleteSync]
    webhooks: WebhookStatusOut
    rate_limit: RateLimitOut | None = Field(description="Null until Strava has answered once")
    circuit: CircuitOut
    last_synced_at: datetime | None
    # A default, so the API document lists it as optional and older clients stay valid (P9.14).
    hevy: HevySyncOut | None = Field(
        default=None,
        description=(
            "Your Hevy sync; null while Hevy is off on this server or you have no Hevy connection"
        ),
    )


@router.get(
    "/status",
    summary="Sync status",
    description=(
        "Latest backfill and incremental run per active athlete, webhook intake and retry "
        "counts, current Strava rate-limit usage, and the circuit breaker state of every "
        "process that talks to Strava. `hevy`: your Hevy connection's first import and "
        "incremental sync, the Hevy request budget and the Hevy client's breakers."
    ),
    response_model=SyncStatusOut,
    responses=UNAUTHORIZED,
)
async def sync_status(
    principal: CurrentUser,
    sessionmaker: SessionmakerDep,
    redis: RedisDep,
    clock: ClockDep,
    settings: SettingsDep,
    athlete_id: Annotated[int | None, Query(description="Our athlete id")] = None,
) -> SyncStatusOut:
    async with sessionmaker() as session:
        reads = ReadRepository(session, principal.user_id)
        athlete_ids = await reads.active_athlete_ids(athlete_id)
        athletes = {a.id: a for a in await reads.athletes(athlete_ids)}
        status = SyncStatusRepository(session, principal.user_id)
        runs = await status.latest_runs(athlete_ids)
        webhooks = await status.webhook_summary()
        last_synced_at = await reads.last_synced_at(athlete_ids)
        hevy_state = await status.hevy_state() if settings.hevy_enabled else None

    now = clock()
    budget = await RateBudget(redis, clock).latest()
    breakers = await read_breakers(redis)
    hevy = None
    if hevy_state is not None:
        hevy = HevySyncOut.of(
            hevy_state,
            await HevyBudget(redis, settings.hevy_requests_per_5min, clock).usage(),
            CircuitOut.of(await read_breakers(redis, prefix=HEVY_BREAKER_KEY_PREFIX), now),
        )
    return SyncStatusOut(
        athletes=[
            AthleteSync(
                athlete_id=aid,
                strava_athlete_id=athletes[aid].strava_athlete_id,
                backfill=RunOut.from_row(
                    runs.get((aid, SyncKind.BACKFILL)), detail=principal.is_owner
                ),
                incremental=RunOut.from_row(
                    runs.get((aid, SyncKind.INCREMENTAL)), detail=principal.is_owner
                ),
            )
            for aid in athlete_ids
        ],
        webhooks=WebhookStatusOut(
            last_received_at=webhooks.last_received_at,
            last_processed_at=webhooks.last_processed_at,
            pending=webhooks.pending,
            processing=webhooks.processing,
            failed=webhooks.failed,
            dead_letters=webhooks.dead_letters,
        ),
        rate_limit=None
        if budget is None
        else RateLimitOut(
            short_ratio=budget.short_ratio,
            daily_ratio=budget.daily_ratio,
            window_start=budget.window_start,
            blocked_until=budget.blocked_until,
        ),
        circuit=CircuitOut.of(breakers, now),
        last_synced_at=last_synced_at,
        hevy=hevy,
    )
