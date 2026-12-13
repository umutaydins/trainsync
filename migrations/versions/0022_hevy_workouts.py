"""workouts.source and hevy_workouts: Hevy workouts as a raw copy plus a projection (P9.14)

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-10

`workouts.source` says who owns a workout: `app` (logged here) or `hevy` (imported, read-only
here). `hevy_workouts` keeps each Hevy workout as Hevy sent it (`raw`), with the workout it is
projected into and the sets the projection could not store, counted by reason. A row hangs on the
user's Hevy connection, like the exercise links, so it goes when the connection goes; its key to
`workouts` is a cascade, so the purge's one `DELETE FROM users` needs no deferred key here
(ADR 0040, "Workout import, in detail").

A rollback removes the imported workouts, and the next sync after an upgrade brings them back from
Hevy.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Rollback (ADR 0026): downgrade() deletes the Hevy workouts and resets the connections' import
# state, then drops what this revision added. Every row the previous code can read stays.
reversible: bool = True


def upgrade() -> None:
    # A constant default: PostgreSQL 16 adds the column without rewriting the table.
    op.add_column(
        "workouts",
        sa.Column("source", sa.String(length=16), server_default=sa.text("'app'"), nullable=False),
    )
    op.create_check_constraint(op.f("ck_workouts_source"), "workouts", "source IN ('app', 'hevy')")
    op.create_table(
        "hevy_workouts",
        sa.Column("user_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("hevy_workout_id", sa.Text(), nullable=False),
        sa.Column("workout_id", sa.BigInteger(), nullable=False),
        sa.Column("raw", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("hevy_updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("projected_sets", sa.Integer(), nullable=False),
        sa.Column(
            "skipped",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "synced_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("projected_sets >= 0", name=op.f("ck_hevy_workouts_projected_sets")),
        sa.CheckConstraint(
            "jsonb_typeof(skipped) = 'object'", name=op.f("ck_hevy_workouts_skipped")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["hevy_connections.user_id"],
            name=op.f("fk_hevy_workouts_user_id_hevy_connections"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workout_id"],
            ["workouts.id"],
            name=op.f("fk_hevy_workouts_workout_id_workouts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "hevy_workout_id", name=op.f("pk_hevy_workouts")),
        sa.UniqueConstraint("workout_id", name=op.f("uq_hevy_workouts_workout_id")),
    )


def downgrade() -> None:
    # Their sets and raw rows go by cascade; a check-in that named one keeps its day.
    op.execute("DELETE FROM workouts WHERE source = 'hevy'")
    op.execute(
        "UPDATE hevy_connections SET backfill_started_at = NULL, backfill_cursor = NULL, "
        "backfill_finished_at = NULL, events_since = NULL, last_synced_at = NULL"
    )
    op.drop_table("hevy_workouts")
    op.drop_column("workouts", "source")  # its check goes with it
