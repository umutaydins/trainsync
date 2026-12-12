"""program_versions, programs.current_version, workouts.program_version_id (P9.4, ADR 0043)

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-12

`program_versions` holds one row per change of a program's content: the whole content after the
change (`snapshot`, format 1, without ids), who made it (`user`, `engine`, `llm`), an optional
reason and, for a revert, the number it restored. A row carries its program's `user_id` (ADR
0035) and goes with its program and with its account; both keys are cascades, so the purge's one
`DELETE FROM users` needs no deferred key. The statistics do not read the table: no trigger of
ADR 0038.

`programs.current_version` is the latest version's number. `workouts.program_version_id` is the
version a workout started under; deleting the program's versions makes it null.

Every program that exists gets version 1, its content as it is now, source `user`, no reason,
dated by the migration. Setting `current_version` bumps each user's data version once per program
through the trigger of `programs` (ADR 0038). A workout already performed keeps no version: the
migration does not guess which content it followed.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Rollback (ADR 0026): downgrade() drops the table and both columns. Every row the previous code
# reads stays. Lost: the history and the workouts' versions. A later upgrade gives every program
# its version 1 again, of the content it has then.
reversible: bool = True

# Copies, not imports: a migration must not change when the application code does
# (`modules/training/models.py`).
CHANGE_SOURCE_CHECK = "change_source IN ('user', 'engine', 'llm')"
RESTORED_VERSION_CHECK = (
    "restored_version IS NULL OR (restored_version >= 1 AND restored_version < version)"
)
REASON_CHECK = "reason IS NULL OR char_length(reason) <= 500"
SNAPSHOT_CHECK = "jsonb_typeof(snapshot) = 'object' AND octet_length(snapshot::text) <= 65536"

# Version 1 of every program in the form of `ProgramSnapshot` (`modules/training/
# program_snapshot.py`, format 1): days by `day_index`, a day's exercises by `position`.
# `start_time::text` keeps a fraction of a second, which `to_char` would drop.
FIRST_VERSIONS = """
    INSERT INTO program_versions (user_id, program_id, version, snapshot, change_source)
    SELECT p.user_id, p.id, 1,
        jsonb_build_object(
            'format', 1, 'name', p.name, 'goal', p.goal, 'weeks', p.weeks,
            'days', COALESCE((
                SELECT jsonb_agg(jsonb_build_object(
                    'name', d.name,
                    'weekday', d.weekday,
                    'start_time', d.start_time::text,
                    'exercises', COALESCE((
                        SELECT jsonb_agg(jsonb_build_object(
                            'exercise_id', e.exercise_id, 'sets', e.sets,
                            'rep_min', e.rep_min, 'rep_max', e.rep_max,
                            'rest_seconds', e.rest_seconds,
                            'start_weight_kg', e.start_weight_kg,
                            'progression', e.progression
                        ) ORDER BY e.position, e.id)
                        FROM program_exercises AS e WHERE e.program_day_id = d.id
                    ), '[]'::jsonb)
                ) ORDER BY d.day_index)
                FROM program_days AS d WHERE d.program_id = p.id
            ), '[]'::jsonb)
        ),
        'user'
    FROM programs AS p
"""


def upgrade() -> None:
    op.create_table(
        "program_versions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("program_id", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("change_source", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("restored_version", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_program_versions_version")),
        sa.CheckConstraint(CHANGE_SOURCE_CHECK, name=op.f("ck_program_versions_change_source")),
        sa.CheckConstraint(
            RESTORED_VERSION_CHECK, name=op.f("ck_program_versions_restored_version")
        ),
        sa.CheckConstraint(REASON_CHECK, name=op.f("ck_program_versions_reason")),
        sa.CheckConstraint(SNAPSHOT_CHECK, name=op.f("ck_program_versions_snapshot")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_program_versions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["program_id"],
            ["programs.id"],
            name=op.f("fk_program_versions_program_id_programs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_program_versions")),
        sa.UniqueConstraint("program_id", "version", name=op.f("uq_program_versions_program_id")),
    )
    op.create_index(
        op.f("ix_program_versions_user_id"), "program_versions", ["user_id", "program_id"]
    )

    # Nullable until every program has its first version.
    op.add_column("programs", sa.Column("current_version", sa.Integer(), nullable=True))
    op.add_column("workouts", sa.Column("program_version_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_workouts_program_version_id_program_versions"),
        "workouts",
        "program_versions",
        ["program_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_workouts_program_version_id"),
        "workouts",
        ["program_version_id"],
        postgresql_where=sa.text("program_version_id IS NOT NULL"),
    )

    # One statement: it cannot half-run, so it needs no guard.
    op.execute(FIRST_VERSIONS)
    op.execute("UPDATE programs SET current_version = 1")
    op.alter_column("programs", "current_version", existing_type=sa.Integer(), nullable=False)
    op.create_check_constraint(
        op.f("ck_programs_current_version"), "programs", "current_version >= 1"
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_workouts_program_version_id"), table_name="workouts")
    op.drop_constraint(
        op.f("fk_workouts_program_version_id_program_versions"), "workouts", type_="foreignkey"
    )
    op.drop_column("workouts", "program_version_id")
    op.drop_constraint(op.f("ck_programs_current_version"), "programs", type_="check")
    op.drop_column("programs", "current_version")
    op.drop_index(op.f("ix_program_versions_user_id"), table_name="program_versions")
    op.drop_table("program_versions")
