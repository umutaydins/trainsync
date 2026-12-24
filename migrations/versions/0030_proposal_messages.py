"""notifications: the claim kind of a proposal's message in the chat (P9.9, ADR 0048)

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-16

The worker sends each proposal of the weekly reviews once to its user's Telegram chat, claimed
before the send (ADR 0012): `proposal` is the kind of that claim, its object id the proposal's
`proposals.id`. The upgrade moves no row and adds no column.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Rollback (ADR 0026): downgrade() deletes the claims of the new kind, which the old check refuses;
# every other claim stays. Lost: the marks that a proposal was sent, so after a new upgrade a
# proposal that still waits, or was applied, and was reviewed that day or the day before is sent a
# second time.
reversible: bool = True

# Copies, not imports: a migration must not change when the application code does
# (`modules/notifications/models.py`).
KINDS_BEFORE = (
    "kind IN ('new_activity', 'checkin_prompt', 'checkin_reminder', 'coach_reminder_before', "
    "'coach_reminder_now', 'coach_nudge_30', 'coach_nudge_90', 'coach_missed', "
    "'coach_workout_start', 'coach_rest_over', 'coach_under_target', 'coach_workout_done', "
    "'stats_digest_week', 'stats_digest_month', 'hevy_workout')"
)
KINDS_AFTER = KINDS_BEFORE[:-1] + ", 'proposal')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_notifications_kind"), "notifications", type_="check")
    op.create_check_constraint(op.f("ck_notifications_kind"), "notifications", KINDS_AFTER)


def downgrade() -> None:
    op.execute("DELETE FROM notifications WHERE kind = 'proposal'")
    op.drop_constraint(op.f("ck_notifications_kind"), "notifications", type_="check")
    op.create_check_constraint(op.f("ck_notifications_kind"), "notifications", KINDS_BEFORE)
