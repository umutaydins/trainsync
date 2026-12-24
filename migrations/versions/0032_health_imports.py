"""health imports: one row per import of an Apple Health export (P9.3, ADR 0050)

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-20

`health_imports` holds what an import of the Health app's export file is: its state, the bytes of
the file the open named, how many of them were received and read, how often a read was claimed, the
counts of what was stored and left out, and why it failed. The token of the upload is stored as its
SHA-256 alone, and only while the import has not ended: a check refuses anything that is not 32
bytes long. The file itself lies in the import's directory of `HEALTH_IMPORT_DIR`, never in a table.

A row carries its `user_id` (ADR 0035) and goes with the account. Its one key is a cascade to
`users` and nothing points to it, so the purge's one `DELETE FROM users` reaches it at the first
level and needs no deferred key. No statistic reads the table: no trigger of ADR 0038. The upgrade
moves no row.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Rollback (ADR 0026): downgrade() drops the table. Lost: every import's row, with its state and
# counts; what the reads stored in `body_measurements` and `daily_totals` stays. A file of an
# import that had not ended stays in the volume, since the code that removes it goes with the
# downgrade: roll back while no import is open, or empty the volume's folder by hand.
reversible: bool = True

# Copies, not imports: a migration must not change when the application code does
# (`modules/apple_health/models.py`).
OPEN = "state IN ('uploading', 'queued', 'reading')"
ENDED = "state IN ('done', 'failed', 'cancelled', 'expired')"
STATE_CHECK = (
    "state IN ('uploading', 'queued', 'reading', 'done', 'failed', 'cancelled', 'expired')"
)
HASH_CHECK = "token_hash IS NULL OR octet_length(token_hash) = 32"
SIZE_CHECK = "size_bytes > 0"
RECEIVED_CHECK = "received_bytes BETWEEN 0 AND size_bytes"
READ_CHECK = "read_bytes BETWEEN 0 AND size_bytes"
ATTEMPTS_CHECK = "attempts BETWEEN 0 AND 4"
COUNTS_CHECK = "jsonb_typeof(counts) = 'object'"
ERROR_CHECK = (
    "error IS NULL OR error IN ('not_a_zip', 'encrypted', 'too_many_members', 'no_health_file', "
    "'several_health_files', 'xml_too_large', 'ratio', 'damaged_zip', 'damaged_ios16', "
    "'damaged', 'no_health_data', 'token_too_long', 'too_deep', 'stopped_too_often', "
    "'worker_stopped')"
)
OPEN_TOKEN_CHECK = f"(token_hash IS NOT NULL) = ({OPEN})"
ENDED_CHECK = f"(finished_at IS NOT NULL) = ({ENDED})"
FAILED_CHECK = "(error IS NOT NULL) = (state = 'failed')"
WHOLE_CHECK = "state NOT IN ('queued', 'reading', 'done') OR received_bytes = size_bytes"


def upgrade() -> None:
    op.create_table(
        "health_imports",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "state", sa.String(length=12), server_default=sa.text("'uploading'"), nullable=False
        ),
        sa.Column("token_hash", sa.LargeBinary(length=32), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("received_bytes", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("read_bytes", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("attempts", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "counts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("error", sa.String(length=32), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(STATE_CHECK, name=op.f("ck_health_imports_state")),
        sa.CheckConstraint(HASH_CHECK, name=op.f("ck_health_imports_token_hash")),
        sa.CheckConstraint(SIZE_CHECK, name=op.f("ck_health_imports_size_bytes")),
        sa.CheckConstraint(RECEIVED_CHECK, name=op.f("ck_health_imports_received_bytes")),
        sa.CheckConstraint(READ_CHECK, name=op.f("ck_health_imports_read_bytes")),
        sa.CheckConstraint(ATTEMPTS_CHECK, name=op.f("ck_health_imports_attempts")),
        sa.CheckConstraint(COUNTS_CHECK, name=op.f("ck_health_imports_counts")),
        sa.CheckConstraint(ERROR_CHECK, name=op.f("ck_health_imports_error")),
        sa.CheckConstraint(OPEN_TOKEN_CHECK, name=op.f("ck_health_imports_open_token")),
        sa.CheckConstraint(ENDED_CHECK, name=op.f("ck_health_imports_ended")),
        sa.CheckConstraint(FAILED_CHECK, name=op.f("ck_health_imports_failed")),
        sa.CheckConstraint(WHOLE_CHECK, name=op.f("ck_health_imports_whole")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_health_imports_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_health_imports")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_health_imports_token_hash")),
    )
    # The list: a user's imports newest first, by id.
    op.create_index(op.f("ix_health_imports_user_id_id"), "health_imports", ["user_id", "id"])
    # At most one import of a user's that has not ended.
    op.create_index(
        op.f("uq_health_imports_open_user"),
        "health_imports",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text(OPEN),
    )


def downgrade() -> None:
    op.drop_index(op.f("uq_health_imports_open_user"), table_name="health_imports")
    op.drop_index(op.f("ix_health_imports_user_id_id"), table_name="health_imports")
    op.drop_table("health_imports")
