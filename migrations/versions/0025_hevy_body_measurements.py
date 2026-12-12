"""body_measurements.source gains hevy; hevy_connections.body_synced_at (P9.16, ADR 0040)

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-12

`body_measurements.source` accepts `hevy`: the weight, body fat and lean mass a user enters in Hevy,
one row per kind and date at 12:00 of that date in the user's zone (ADR 0042), ranked below every
other source in a day's value. `hevy_connections.body_synced_at` is when the user's body read last
wrote; while it is null, the next read takes every page of Hevy's list (ADR 0040, "Body
measurements"). The upgrade moves no row; `ADD CONSTRAINT` checks the existing rows, each of a
source the older check allows.

A rollback deletes every `hevy` row, which the older check refuses; the trigger of ADR 0038 bumps
the data version of each user it deletes a row of. After a later upgrade `body_synced_at` is null
again, so the next body read takes every page and Hevy gives the rows back.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Rollback (ADR 0026): downgrade() deletes the `hevy` rows of `body_measurements`, then drops what
# this revision added. Every row the previous code can read stays.
reversible: bool = True

# Copies, not imports: a migration must not change when the application code does
# (`modules/body/models.py`).
SOURCE_BEFORE = "source IN ('manual', 'apple_health', 'apple_health_export', 'checkin')"
SOURCE_AFTER = SOURCE_BEFORE[:-1] + ", 'hevy')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_body_measurements_source"), "body_measurements", type_="check")
    op.create_check_constraint(
        op.f("ck_body_measurements_source"), "body_measurements", SOURCE_AFTER
    )
    op.add_column(
        "hevy_connections", sa.Column("body_synced_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("hevy_connections", "body_synced_at")
    op.execute("DELETE FROM body_measurements WHERE source = 'hevy'")
    op.drop_constraint(op.f("ck_body_measurements_source"), "body_measurements", type_="check")
    op.create_check_constraint(
        op.f("ck_body_measurements_source"), "body_measurements", SOURCE_BEFORE
    )
