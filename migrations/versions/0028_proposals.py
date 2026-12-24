"""proposals; user_settings.auto_apply_minor (P9.5, ADR 0045)

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-15

`proposals` holds what the weekly review proposes to change, one row per proposal: the program and
the version the changes were computed against, the local Sunday it reviews, the typed changes
(`payload`) with their reasons, its status, the version its approval wrote with the changes that
went into it (`applied_changes`), and the user's note. At most one proposal per program is
pending. A row carries its `user_id` (ADR 0035) and goes with its program and with its account;
both keys are cascades, so the purge's one `DELETE FROM users` needs no deferred key. The
statistics do not read the table: no trigger of ADR 0038. `kind` `nutrition` (P9.6) and `source`
`llm` (P9.7) exist as values that nothing writes yet.

`user_settings.auto_apply_minor` is the user's choice whether the review applies minor changes
without asking; null means `AUTO_APPLY_MINOR` (ADR 0036).

The upgrade moves no row.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Rollback (ADR 0026): downgrade() drops the table and the column. Every row the previous code
# reads stays, the versions an approval wrote (`program_versions`, source `engine`) and the
# programs' content with them. Lost: every proposal with its decision and note, and each user's
# choice on minor changes.
reversible: bool = True

# Copies, not imports: a migration must not change when the application code does
# (`modules/proposals/models.py`).
KIND_CHECK = "kind IN ('program', 'nutrition')"
SOURCE_CHECK = "source IN ('rules', 'llm')"
STATUS_CHECK = "status IN ('pending', 'approved', 'rejected', 'expired', 'applied')"
PROGRAM_CHECK = (
    "(kind = 'program') = (program_id IS NOT NULL) AND "
    "(kind = 'program') = (base_version IS NOT NULL)"
)
BASE_VERSION_CHECK = "base_version IS NULL OR base_version >= 1"
DECIDED_CHECK = "(status = 'pending') = (decided_at IS NULL)"
APPLIED_CHECK = (
    "(kind = 'program' AND status IN ('approved', 'applied')) = (applied_version IS NOT NULL)"
)
APPLIED_VERSION_CHECK = "applied_version IS NULL OR applied_version > base_version"
APPLIED_CHANGES_CHECK = (
    "(status IN ('approved', 'applied')) = (applied_changes IS NOT NULL) AND "
    "(applied_changes IS NULL OR cardinality(applied_changes) >= 1)"
)
NOTE_CHECK = "note IS NULL OR (status = 'rejected' AND char_length(note) BETWEEN 1 AND 500)"
# `<> '[]'`, not `jsonb_array_length`: PostgreSQL does not promise the order of an `AND`, and the
# length of an object raises instead of refusing.
PAYLOAD_CHECK = (
    "jsonb_typeof(payload) = 'array' AND payload <> '[]'::jsonb AND "
    "octet_length(payload::text) <= 131072"
)
REASONS_CHECK = (
    "jsonb_typeof(reasons) = 'array' AND reasons <> '[]'::jsonb AND "
    "octet_length(reasons::text) <= 131072"
)


def upgrade() -> None:
    op.create_table(
        "proposals",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("program_id", sa.BigInteger(), nullable=True),
        sa.Column("base_version", sa.Integer(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'pending'"), nullable=False
        ),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("review_date", sa.Date(), nullable=False),
        sa.Column("applied_version", sa.Integer(), nullable=True),
        sa.Column("applied_changes", postgresql.ARRAY(sa.Integer()), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(KIND_CHECK, name=op.f("ck_proposals_kind")),
        sa.CheckConstraint(SOURCE_CHECK, name=op.f("ck_proposals_source")),
        sa.CheckConstraint(STATUS_CHECK, name=op.f("ck_proposals_status")),
        sa.CheckConstraint(PROGRAM_CHECK, name=op.f("ck_proposals_program")),
        sa.CheckConstraint(BASE_VERSION_CHECK, name=op.f("ck_proposals_base_version")),
        sa.CheckConstraint(DECIDED_CHECK, name=op.f("ck_proposals_decided")),
        sa.CheckConstraint(APPLIED_CHECK, name=op.f("ck_proposals_applied")),
        sa.CheckConstraint(APPLIED_VERSION_CHECK, name=op.f("ck_proposals_applied_version")),
        sa.CheckConstraint(APPLIED_CHANGES_CHECK, name=op.f("ck_proposals_applied_changes")),
        sa.CheckConstraint(NOTE_CHECK, name=op.f("ck_proposals_note")),
        sa.CheckConstraint(PAYLOAD_CHECK, name=op.f("ck_proposals_payload")),
        sa.CheckConstraint(REASONS_CHECK, name=op.f("ck_proposals_reasons")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_proposals_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["program_id"],
            ["programs.id"],
            name=op.f("fk_proposals_program_id_programs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_proposals")),
    )
    # The list: a user's proposals newest first, by id.
    op.create_index(op.f("ix_proposals_user_id"), "proposals", ["user_id", "id"])
    # The cascade from a deleted program, and the look-up of a program's review of one week.
    op.create_index(op.f("ix_proposals_program_id"), "proposals", ["program_id", "review_date"])
    # At most one pending proposal per program; a proposal without a program is not counted.
    op.create_index(
        op.f("uq_proposals_pending_program"),
        "proposals",
        ["program_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.add_column("user_settings", sa.Column("auto_apply_minor", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("user_settings", "auto_apply_minor")
    op.drop_index(op.f("uq_proposals_pending_program"), table_name="proposals")
    op.drop_index(op.f("ix_proposals_program_id"), table_name="proposals")
    op.drop_index(op.f("ix_proposals_user_id"), table_name="proposals")
    op.drop_table("proposals")
