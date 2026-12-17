"""apple health: the ingest token of a user, and one total of a day per kind (P9.2, ADR 0049)

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-17

`health_ingest_tokens` holds the SHA-256 of the one token a user's Shortcut sends with
`POST /v1/health/ingest`, never the token: a check refuses anything that is not 32 bytes long.
`daily_totals` holds steps and active energy, one value per user, kind, day and source; the day is
the date the phone wrote. Weights and the other samples go into `body_measurements`, whose checks
know the source `apple_health` since 0024.

No statistic reads the new tables, so neither has the trigger of ADR 0038. The upgrade moves no row.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Rollback (ADR 0026): downgrade() drops both tables. Lost: every token, so each user makes a new
# one and puts it into the Shortcut, and every total older than the days the Shortcut still sends.
# The samples in `body_measurements` stay.
reversible: bool = True

# Copies, not imports: a migration must not change when the application code does
# (`modules/apple_health/models.py`, `modules/body/models.py`).
HASH_CHECK = "octet_length(token_hash) = 32"
KIND_CHECK = "kind IN ('steps', 'active_kcal')"
# `apple_health_export` is P9.3's.
SOURCE_CHECK = "source IN ('apple_health', 'apple_health_export')"
VALUE_CHECK = (
    "value > 0 AND value < CASE kind WHEN 'steps' THEN 1000000 WHEN 'active_kcal' THEN 20000 END"
)


def upgrade() -> None:
    op.create_table(
        "health_ingest_tokens",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_request_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_data_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(HASH_CHECK, name=op.f("ck_health_ingest_tokens_token_hash")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_health_ingest_tokens_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_health_ingest_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_health_ingest_tokens_token_hash")),
    )
    op.create_table(
        "daily_totals",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("source", sa.String(length=24), nullable=False),
        sa.Column("value", sa.Numeric(8, 2), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(KIND_CHECK, name=op.f("ck_daily_totals_kind")),
        sa.CheckConstraint(SOURCE_CHECK, name=op.f("ck_daily_totals_source")),
        sa.CheckConstraint(VALUE_CHECK, name=op.f("ck_daily_totals_value")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_daily_totals_user_id_users"),
            ondelete="CASCADE",
        ),
        # Also what a range of days of one kind is read by.
        sa.PrimaryKeyConstraint("user_id", "kind", "date", "source", name=op.f("pk_daily_totals")),
    )


def downgrade() -> None:
    op.drop_table("daily_totals")
    op.drop_table("health_ingest_tokens")
