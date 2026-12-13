"""hevy_exercise_links: Hevy exercise templates tied to trainsync exercises (P9.13, ADR 0040)

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-10

One row per user and Hevy template. A link hangs on the user's Hevy connection, not on the user, so
it goes when the connection goes and the purge reaches it through `users -> hevy_connections`
(ADR 0040, "Exercise links, in detail"). A linked exercise cannot be deleted while a link points
at it; that key is checked at commit (`DEFERRABLE INITIALLY DEFERRED`), because the purge's one
`DELETE FROM users` removes the user's exercises before the cascade through `hevy_connections`
reaches the links. `origin` says who decided: the committed map, the sync, or the user.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Rollback (ADR 0026): downgrade() drops the new table, which only the new code writes.
reversible: bool = True


def upgrade() -> None:
    op.create_table(
        "hevy_exercise_links",
        sa.Column("user_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("hevy_template_id", sa.Text(), nullable=False),
        sa.Column("exercise_id", sa.Integer(), nullable=True),
        sa.Column("hevy_title", sa.Text(), nullable=False),
        sa.Column("hevy_type", sa.Text(), nullable=False),
        sa.Column("hevy_primary_muscle", sa.Text(), nullable=True),
        sa.Column(
            "hevy_secondary_muscles",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("hevy_equipment", sa.Text(), nullable=True),
        sa.Column("origin", sa.String(length=16), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "origin IN ('builtin', 'created', 'untracked', 'pending', 'manual')",
            name=op.f("ck_hevy_exercise_links_origin"),
        ),
        sa.CheckConstraint(
            "origin = 'manual' OR (origin IN ('builtin', 'created')) = (exercise_id IS NOT NULL)",
            name=op.f("ck_hevy_exercise_links_exercise"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["hevy_connections.user_id"],
            name=op.f("fk_hevy_exercise_links_user_id_hevy_connections"),
            ondelete="CASCADE",
        ),
        # Checked at commit: the purge's one `DELETE FROM users` removes the user's exercises a
        # cascade level before the links (ADR 0040, "Exercise links, in detail").
        sa.ForeignKeyConstraint(
            ["exercise_id"],
            ["exercises.id"],
            name=op.f("fk_hevy_exercise_links_exercise_id_exercises"),
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.PrimaryKeyConstraint("user_id", "hevy_template_id", name=op.f("pk_hevy_exercise_links")),
    )
    op.create_index(
        op.f("ix_hevy_exercise_links_user_id_exercise_id"),
        "hevy_exercise_links",
        ["user_id", "exercise_id"],
    )


def downgrade() -> None:
    op.drop_table("hevy_exercise_links")  # the index goes with it
