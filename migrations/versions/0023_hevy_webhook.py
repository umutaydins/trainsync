"""webhook_events.source; the claim kind of the Hevy workout summary (P9.15)

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-11

`webhook_events.source` says who sent an event: `strava` (every row before this revision) or `hevy`
(`POST /webhooks/hevy`). Both share the table, the job and the retry cron of ADR 0008.
`hevy_workout` is the claim kind of a Hevy workout's summary; its object id is the `workouts.id`
of that workout (ADR 0012, 0040).

A rollback deletes the stored Hevy events, which the older code would read as Strava events and
fail into dead letters; the incremental sync brings their workouts anyway. It also deletes the
`hevy_workout` claims: a summary is queued only when a workout is inserted, so none is sent again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Rollback (ADR 0026): downgrade() deletes the Hevy events and the Hevy summary claims, then drops
# what this revision added. Every row the previous code can read stays.
reversible: bool = True

KINDS_BEFORE = (
    "kind IN ('new_activity', 'checkin_prompt', 'checkin_reminder', 'coach_reminder_before', "
    "'coach_reminder_now', 'coach_nudge_30', 'coach_nudge_90', 'coach_missed', "
    "'coach_workout_start', 'coach_rest_over', 'coach_under_target', 'coach_workout_done', "
    "'stats_digest_week', 'stats_digest_month')"
)
KINDS_AFTER = KINDS_BEFORE[:-1] + ", 'hevy_workout')"


def upgrade() -> None:
    # A constant default: PostgreSQL 16 adds the column without rewriting the table, and every
    # existing row reads `strava`.
    op.add_column(
        "webhook_events",
        sa.Column(
            "source", sa.String(length=16), server_default=sa.text("'strava'"), nullable=False
        ),
    )
    op.create_check_constraint(
        op.f("ck_webhook_events_source"), "webhook_events", "source IN ('strava', 'hevy')"
    )
    op.drop_constraint(op.f("ck_notifications_kind"), "notifications", type_="check")
    op.create_check_constraint(op.f("ck_notifications_kind"), "notifications", KINDS_AFTER)


def downgrade() -> None:
    op.execute("DELETE FROM notifications WHERE kind = 'hevy_workout'")
    op.drop_constraint(op.f("ck_notifications_kind"), "notifications", type_="check")
    op.create_check_constraint(op.f("ck_notifications_kind"), "notifications", KINDS_BEFORE)
    op.execute("DELETE FROM webhook_events WHERE source = 'hevy'")
    op.drop_constraint(op.f("ck_webhook_events_source"), "webhook_events", type_="check")
    op.drop_column("webhook_events", "source")
