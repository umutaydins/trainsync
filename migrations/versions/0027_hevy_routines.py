"""hevy_routines, hevy_connections.routines_created and routine_writes, the `pushed` link origin
(P9.17, ADR 0040, "Routine push")

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-12

`hevy_routines` maps each day of a user's active program to the Hevy routine trainsync keeps for
it: one row per user and day, with the routine's and its folder's ids at Hevy, the program version
it was last written for, the SHA-256 of the payload last sent, when it was written, the marker of
a create whose result is not stored yet (`create_sent_at`), and a fixed error word. A null routine
id is a routine not made yet. A row hangs on the user's Hevy connection, like the links and the
Hevy workouts, and on the program day; both keys are cascades, so the purge's one
`DELETE FROM users` needs no deferred key (ADR 0040, "Workout import, in detail"). A day keeps
its row through every program version (ADR 0043). The statistics do not read the table: no
trigger of ADR 0038.

`hevy_connections.routines_created` counts the routines the connection made at Hevy, so that
`GET /v1/me/hevy` can report those trainsync no longer updates. `routine_writes` keeps, for each
of Hevy's per-account limits (folder creates, routine creates, routine updates), the times of the
writes within the last five minutes.

`hevy_exercise_links.origin` gains `pushed`: a custom template the routine push made at Hevy for
one of the user's exercises, which it links to that exercise.

The upgrade moves no row; `ADD CONSTRAINT` checks the existing links, each of an origin the older
checks allow.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Rollback (ADR 0026): downgrade() turns every `pushed` link into a `manual` one, then drops what
# this revision added. Every row the previous code reads stays, and a Hevy workout keeps the day
# the back-link gave it (the previous code never writes a Hevy workout's `program_day_id`). Lost:
# which Hevy routines and folder are trainsync's, so after an upgrade again the next push creates
# every routine anew and the old ones stay in Hevy, not counted; the pacing log, so a push right
# after it may meet one of Hevy's per-account limits once (a `429` that closes the shared window
# until its end); and that a `manual` link was `pushed`.
reversible: bool = True

# Copies, not imports: a migration must not change when the application code does
# (`modules/hevy/models.py`).
ORIGIN_BEFORE = "origin IN ('builtin', 'created', 'untracked', 'pending', 'manual')"
ORIGIN_AFTER = "origin IN ('builtin', 'created', 'untracked', 'pending', 'manual', 'pushed')"
EXERCISE_BEFORE = (
    "origin = 'manual' OR (origin IN ('builtin', 'created')) = (exercise_id IS NOT NULL)"
)
EXERCISE_AFTER = (
    "origin = 'manual' OR (origin IN ('builtin', 'created', 'pushed')) = (exercise_id IS NOT NULL)"
)


def upgrade() -> None:
    # Constant defaults: PostgreSQL 16 adds both columns without rewriting the table.
    op.add_column(
        "hevy_connections",
        sa.Column("routines_created", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_hevy_connections_routines_created"), "hevy_connections", "routines_created >= 0"
    )
    op.add_column(
        "hevy_connections",
        sa.Column(
            "routine_writes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        op.f("ck_hevy_connections_routine_writes"),
        "hevy_connections",
        "jsonb_typeof(routine_writes) = 'object'",
    )
    op.create_table(
        "hevy_routines",
        sa.Column("user_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("program_day_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("hevy_routine_id", sa.Text(), nullable=True),
        sa.Column("hevy_folder_id", sa.BigInteger(), nullable=True),
        sa.Column("program_version", sa.Integer(), nullable=False),
        sa.Column("payload_hash", sa.LargeBinary(length=32), nullable=True),
        sa.Column("pushed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("create_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.CheckConstraint("program_version >= 1", name=op.f("ck_hevy_routines_program_version")),
        sa.CheckConstraint(
            "payload_hash IS NULL OR octet_length(payload_hash) = 32",
            name=op.f("ck_hevy_routines_payload_hash"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["hevy_connections.user_id"],
            name=op.f("fk_hevy_routines_user_id_hevy_connections"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["program_day_id"],
            ["program_days.id"],
            name=op.f("fk_hevy_routines_program_day_id_program_days"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "program_day_id", name=op.f("pk_hevy_routines")),
        # One routine stands for one day of the user's; a null id (not made yet) is not counted.
        sa.UniqueConstraint("user_id", "hevy_routine_id", name=op.f("uq_hevy_routines_user_id")),
    )
    # The cascade from a removed day looks the rows up by the day alone.
    op.create_index(op.f("ix_hevy_routines_program_day_id"), "hevy_routines", ["program_day_id"])
    op.drop_constraint(op.f("ck_hevy_exercise_links_origin"), "hevy_exercise_links", type_="check")
    op.create_check_constraint(
        op.f("ck_hevy_exercise_links_origin"), "hevy_exercise_links", ORIGIN_AFTER
    )
    op.drop_constraint(
        op.f("ck_hevy_exercise_links_exercise"), "hevy_exercise_links", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_hevy_exercise_links_exercise"), "hevy_exercise_links", EXERCISE_AFTER
    )


def downgrade() -> None:
    # The previous code knows no `pushed`: such a link stays, as the user's own choice.
    op.execute("UPDATE hevy_exercise_links SET origin = 'manual' WHERE origin = 'pushed'")
    op.drop_constraint(
        op.f("ck_hevy_exercise_links_exercise"), "hevy_exercise_links", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_hevy_exercise_links_exercise"), "hevy_exercise_links", EXERCISE_BEFORE
    )
    op.drop_constraint(op.f("ck_hevy_exercise_links_origin"), "hevy_exercise_links", type_="check")
    op.create_check_constraint(
        op.f("ck_hevy_exercise_links_origin"), "hevy_exercise_links", ORIGIN_BEFORE
    )
    op.drop_index(op.f("ix_hevy_routines_program_day_id"), table_name="hevy_routines")
    op.drop_table("hevy_routines")
    op.drop_column("hevy_connections", "routine_writes")  # its check goes with it
    op.drop_column("hevy_connections", "routines_created")  # its check goes with it
