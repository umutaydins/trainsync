"""hevy_connections and hevy_api_keys: a Hevy connection per user (P9.12, ADR 0040)

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-09

One connection per user and one user per Hevy account. The API key lives in a table of its own,
encrypted, so the export can leave the whole table out.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Rollback (ADR 0026): downgrade() drops the two new tables, which only the new code writes.
reversible: bool = True


def upgrade() -> None:
    op.create_table(
        "hevy_connections",
        sa.Column("user_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("hevy_user_id", sa.Text(), nullable=False),
        sa.Column("username", sa.Text(), nullable=True),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'active'"), nullable=False
        ),
        sa.Column("push_routines", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "connected_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("backfill_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("backfill_cursor", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("backfill_finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("events_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_webhook_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('active', 'invalid', 'disconnecting')",
            name=op.f("ck_hevy_connections_status"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_hevy_connections_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_hevy_connections")),
        sa.UniqueConstraint("hevy_user_id", name=op.f("uq_hevy_connections_hevy_user_id")),
    )
    op.create_table(
        "hevy_api_keys",
        sa.Column("user_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("api_key_enc", sa.LargeBinary(), nullable=False),
        sa.Column("webhook_secret_hash", sa.LargeBinary(length=32), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["hevy_connections.user_id"],
            name=op.f("fk_hevy_api_keys_user_id_hevy_connections"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_hevy_api_keys")),
        sa.UniqueConstraint(
            "webhook_secret_hash", name=op.f("uq_hevy_api_keys_webhook_secret_hash")
        ),
    )


def downgrade() -> None:
    op.drop_table("hevy_api_keys")
    op.drop_table("hevy_connections")
