"""proposals: one pending nutrition proposal per user, and none ever applied (P9.6, ADR 0046)

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-16

A calorie or protein target is proposed as a row of `kind` `nutrition`.
`uq_proposals_pending_program` counts programs, and such a row has none: the new index holds at
most one pending per user. `applied` is what a review wrote without asking, which
`auto_apply_minor` allows for a program's minor changes alone: the new check refuses it for a
nutrition proposal, whatever the code does.

No row of the kind exists before this version, so neither statement can fail on data. The upgrade
moves no row and adds no column.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Rollback (ADR 0026): downgrade() deletes the nutrition proposals, because the code of 0028 cannot
# read their changes: one such row would end the user's list of proposals with a 500. Lost: those
# proposals with their decisions and notes. The targets an approval wrote stay in
# `nutrition_profile`, and every program proposal stays as it is.
reversible: bool = True

# Copies, not imports: a migration must not change when the application code does
# (`modules/proposals/models.py`).
NEVER_APPLIED_CHECK = "kind <> 'nutrition' OR status <> 'applied'"
PENDING_NUTRITION = "status = 'pending' AND kind = 'nutrition'"


def upgrade() -> None:
    op.create_check_constraint(
        op.f("ck_proposals_nutrition_never_applied"), "proposals", NEVER_APPLIED_CHECK
    )
    op.create_index(
        op.f("uq_proposals_pending_nutrition"),
        "proposals",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text(PENDING_NUTRITION),
    )


def downgrade() -> None:
    op.drop_index(op.f("uq_proposals_pending_nutrition"), table_name="proposals")
    op.drop_constraint(
        op.f("ck_proposals_nutrition_never_applied"), table_name="proposals", type_="check"
    )
    op.execute("DELETE FROM proposals WHERE kind = 'nutrition'")
