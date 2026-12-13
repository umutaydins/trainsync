"""body_measurements replaces body_metrics; goals (P9.1, ADR 0042)

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-12

`body_measurements` holds one row per sample of a kind (weight, body fat, lean mass, height, BMI,
resting heart rate), unique per user by its dedup key. Every `body_metrics` row moves into it as a
day entry: kind `weight`, source `manual`, `measured_at` at 12:00 of its date in the user's time
zone (`users.timezone`, so the local date holds through a later change of zone), and the day key
`sha256('day|weight|YYYY-MM-DD')`. Then `body_metrics` is dropped. A time zone that PostgreSQL does
not know, on a user with rows to move, stops the upgrade: nothing is moved and nothing dropped.

`goals` holds a user's goals: at most one active goal per kind, and per exercise for `e1rm`. Its
key to `exercises` is a plain one: `goals` and `exercises` both hang on `users` at the first
cascade level, so the one `DELETE FROM users` of an account's purge passes.

The statistics read both tables, so both carry the trigger of ADR 0038.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Rollback (ADR 0026): downgrade() rebuilds `body_metrics` with each user's latest weight of each
# local day, the rows the previous code reads, and drops both tables. Lost: the other kinds, the
# earlier weights of a day and the goals, which the previous code knows nothing of.
reversible: bool = True

BUMP = "bump_user_data_version"

# Copies, not imports: a migration must not change when the application code does
# (`modules/body/models.py`, `modules/stats/models.py`).
KIND_CHECK = "kind IN ('weight', 'body_fat_pct', 'lean_mass_kg', 'height_cm', 'bmi', 'resting_hr')"
SOURCE_CHECK = "source IN ('manual', 'apple_health', 'apple_health_export', 'checkin')"
UNIT_CHECK = (
    "unit = CASE kind WHEN 'weight' THEN 'kg' WHEN 'body_fat_pct' THEN '%' "
    "WHEN 'lean_mass_kg' THEN 'kg' WHEN 'height_cm' THEN 'cm' WHEN 'bmi' THEN 'kg/m2' "
    "WHEN 'resting_hr' THEN 'bpm' END"
)
VALUE_CHECK = (
    "value > 0 AND value < CASE kind WHEN 'weight' THEN 500 WHEN 'body_fat_pct' THEN 100 "
    "WHEN 'lean_mass_kg' THEN 500 WHEN 'height_cm' THEN 300 WHEN 'bmi' THEN 200 "
    "WHEN 'resting_hr' THEN 300 END"
)
GOAL_KIND_CHECK = "kind IN ('weight', 'body_fat_pct', 'e1rm', 'weekly_volume', 'running_km')"
GOAL_EXERCISE_CHECK = "(kind = 'e1rm') = (exercise_id IS NOT NULL)"
GOAL_TARGET_CHECK = (
    "target > 0 AND target < CASE kind WHEN 'weight' THEN 500 WHEN 'body_fat_pct' THEN 100 "
    "WHEN 'e1rm' THEN 1000 WHEN 'weekly_volume' THEN 1000000 WHEN 'running_km' THEN 1000 END"
)

# Each row a day entry at 12:00 local time, keyed as `modules/body/keys.py` keys a day entry.
MOVE = """
    INSERT INTO body_measurements (user_id, measured_at, kind, value, unit, source, dedup_key)
    SELECT m.user_id,
           (m.date + time '12:00') AT TIME ZONE u.timezone,
           'weight', m.weight_kg, 'kg', 'manual',
           encode(sha256(convert_to('day|weight|' || to_char(m.date, 'YYYY-MM-DD'), 'UTF8')), 'hex')
    FROM body_metrics AS m JOIN users AS u ON u.id = m.user_id
    ORDER BY m.user_id, m.date
"""
# The old table goes only when every row arrived; the exception rolls the upgrade back.
MOVED_ALL = """
    DO $$
    BEGIN
      IF (SELECT count(*) FROM body_measurements) <> (SELECT count(*) FROM body_metrics) THEN
        RAISE EXCEPTION USING MESSAGE = 'migration 0024: not every body_metrics row was moved';
      END IF;
    END $$
"""
# Each user's latest weight of each local day (all sources rank equal in P9.1, ADR 0042).
MOVE_BACK = """
    INSERT INTO body_metrics (user_id, date, weight_kg)
    SELECT DISTINCT ON (m.user_id, day)
           m.user_id, (m.measured_at AT TIME ZONE u.timezone)::date AS day, m.value
    FROM body_measurements AS m JOIN users AS u ON u.id = m.user_id
    WHERE m.kind = 'weight'
    ORDER BY m.user_id, day, m.measured_at DESC, m.id DESC
"""


def _bump_on(table: str) -> None:
    op.execute(
        f"CREATE TRIGGER {BUMP} AFTER INSERT OR UPDATE OR DELETE ON {table}"
        f" FOR EACH ROW EXECUTE FUNCTION {BUMP}()"
    )


def upgrade() -> None:
    op.create_table(
        "body_measurements",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("measured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("value", sa.Numeric(7, 2), nullable=False),
        sa.Column("unit", sa.String(length=8), nullable=False),
        sa.Column("source", sa.String(length=24), nullable=False),
        sa.Column("source_name", sa.String(length=100), nullable=True),
        sa.Column("dedup_key", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(KIND_CHECK, name=op.f("ck_body_measurements_kind")),
        sa.CheckConstraint(SOURCE_CHECK, name=op.f("ck_body_measurements_source")),
        sa.CheckConstraint(UNIT_CHECK, name=op.f("ck_body_measurements_unit")),
        sa.CheckConstraint(VALUE_CHECK, name=op.f("ck_body_measurements_value")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_body_measurements_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_body_measurements")),
        sa.UniqueConstraint(
            "user_id", "dedup_key", name=op.f("uq_body_measurements_user_dedup_key")
        ),
    )
    op.create_index(
        op.f("ix_body_measurements_user_kind_measured_at"),
        "body_measurements",
        ["user_id", "kind", "measured_at"],
    )
    # Before the move: the trigger bumps each user's data version once per moved row.
    _bump_on("body_measurements")
    op.execute(MOVE)
    op.execute(MOVED_ALL)
    op.drop_table("body_metrics")  # its trigger (0018) goes with it

    op.create_table(
        "goals",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("target", sa.Numeric(9, 2), nullable=False),
        sa.Column("target_date", sa.Date(), nullable=True),
        sa.Column("exercise_id", sa.Integer(), nullable=True),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(GOAL_KIND_CHECK, name=op.f("ck_goals_kind")),
        sa.CheckConstraint(GOAL_EXERCISE_CHECK, name=op.f("ck_goals_exercise")),
        sa.CheckConstraint(GOAL_TARGET_CHECK, name=op.f("ck_goals_target")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_goals_user_id_users"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["exercise_id"], ["exercises.id"], name=op.f("fk_goals_exercise_id_exercises")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_goals")),
    )
    op.create_index(op.f("ix_goals_user_id"), "goals", ["user_id"])
    op.create_index(
        op.f("uq_goals_active_kind"),
        "goals",
        ["user_id", "kind"],
        unique=True,
        postgresql_where=sa.text("active AND exercise_id IS NULL"),
    )
    op.create_index(
        op.f("uq_goals_active_exercise"),
        "goals",
        ["user_id", "exercise_id"],
        unique=True,
        postgresql_where=sa.text("active AND exercise_id IS NOT NULL"),
    )
    _bump_on("goals")


def downgrade() -> None:
    op.drop_table("goals")  # its indexes and trigger go with it
    # As at 0023: the columns in 0023's order (0016 added `user_id` last), the same names.
    op.create_table(
        "body_metrics",
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("weight_kg", sa.Numeric(5, 2), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(
            "weight_kg > 0 AND weight_kg < 500", name=op.f("ck_body_metrics_weight_kg")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_body_metrics_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "date", name=op.f("pk_body_metrics")),
    )
    _bump_on("body_metrics")
    op.execute(MOVE_BACK)
    op.drop_table("body_measurements")  # its index and trigger go with it
