"""Body measurements: one row per sample of a kind, unique per user by its dedup key (ADR 0042).
And the totals of a day, steps and active energy: one value per user, kind, day and source
(ADR 0049)."""

from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from trainsync.core.orm import Base, check_in, owner_id, utc_timestamp


class MeasurementKind(StrEnum):
    WEIGHT = "weight"
    BODY_FAT_PCT = "body_fat_pct"
    LEAN_MASS_KG = "lean_mass_kg"
    HEIGHT_CM = "height_cm"
    BMI = "bmi"
    RESTING_HR = "resting_hr"


class MeasurementSource(StrEnum):
    """Who wrote a sample (ADR 0042). `hevy` (P9.16) ranks below the others in a day's value."""

    MANUAL = "manual"  # entered by the user; also every row moved from `body_metrics` (0024)
    APPLE_HEALTH = "apple_health"  # the Shortcut, by `POST /v1/health/ingest` (P9.2)
    APPLE_HEALTH_EXPORT = "apple_health_export"  # the export file, read by the worker (P9.3)
    CHECKIN = "checkin"  # the check-in's `body_weight_kg`
    HEVY = "hevy"  # Hevy's body measurements, one per kind and date (P9.16)


# One unit per kind, and nothing here converts: what comes in another unit is converted before it
# gets here (`modules/apple_health/kinds.py`).
KIND_UNITS: dict[MeasurementKind, str] = {
    MeasurementKind.WEIGHT: "kg",
    MeasurementKind.BODY_FAT_PCT: "%",
    MeasurementKind.LEAN_MASS_KG: "kg",
    MeasurementKind.HEIGHT_CM: "cm",
    MeasurementKind.BMI: "kg/m2",
    MeasurementKind.RESTING_HR: "bpm",
}
# Exclusive upper bounds of a value; every value is above 0.
KIND_LIMITS: dict[MeasurementKind, int] = {
    MeasurementKind.WEIGHT: 500,
    MeasurementKind.BODY_FAT_PCT: 100,
    MeasurementKind.LEAN_MASS_KG: 500,
    MeasurementKind.HEIGHT_CM: 300,
    MeasurementKind.BMI: 200,
    MeasurementKind.RESTING_HR: 300,
}


class TotalKind(StrEnum):
    """What has one value per day instead of samples (ADR 0049)."""

    STEPS = "steps"
    ACTIVE_KCAL = "active_kcal"


class TotalSource(StrEnum):
    """Who worked out a day's total."""

    APPLE_HEALTH = "apple_health"  # the phone, for the Shortcut (P9.2)
    APPLE_HEALTH_EXPORT = "apple_health_export"  # the export file, read by the worker (P9.3)


# Exclusive upper bounds of a day's total, in steps and in kcal; every total is above 0.
TOTAL_LIMITS: dict[TotalKind, int] = {
    TotalKind.STEPS: 1_000_000,
    TotalKind.ACTIVE_KCAL: 20_000,
}


def kind_case[K: StrEnum](values: Mapping[K, str | int]) -> str:
    """`CASE kind WHEN 'weight' THEN 'kg' … END`: a check that depends on the row's kind."""
    whens = " ".join(
        f"WHEN '{kind}' THEN " + (f"'{value}'" if isinstance(value, str) else str(value))
        for kind, value in values.items()
    )
    return f"CASE kind {whens} END"


class BodyMeasurement(Base):
    """A sample, or a day entry: one weight per user and local date, the last writer wins. The
    two forms of `dedup_key` are ADR 0042's sample key and day key."""

    __tablename__ = "body_measurements"
    __table_args__ = (
        CheckConstraint(check_in("kind", MeasurementKind), name="kind"),
        CheckConstraint(check_in("source", MeasurementSource), name="source"),
        CheckConstraint(f"unit = {kind_case(KIND_UNITS)}", name="unit"),
        CheckConstraint(f"value > 0 AND value < {kind_case(KIND_LIMITS)}", name="value"),
        # Per user, not inside the hash: the same sample of two users is two rows (ADR 0035).
        UniqueConstraint("user_id", "dedup_key", name="uq_body_measurements_user_dedup_key"),
        Index("ix_body_measurements_user_kind_measured_at", "user_id", "kind", "measured_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = owner_id()
    measured_at: Mapped[datetime] = utc_timestamp()
    kind: Mapped[str] = mapped_column(String(16))
    value: Mapped[Decimal] = mapped_column(Numeric(7, 2))
    unit: Mapped[str] = mapped_column(String(8))
    source: Mapped[str] = mapped_column(String(24))
    source_name: Mapped[str | None] = mapped_column(String(100))  # e.g. "Xiaomi Home"
    dedup_key: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = utc_timestamp(default_now=True)


class DailyTotal(Base):
    """One value per user, kind, day and source: nothing is added up here. Under `apple_health`
    the phone worked it out and sent it (ADR 0049), and `date` is the day the phone wrote, whatever
    the account's time zone. Under `apple_health_export` the import worked it out from the export
    file (ADR 0050): the largest sum of one source that day, and `date` is the day on which its
    records start, in the time zone the account had when the file was read."""

    __tablename__ = "daily_totals"
    __table_args__ = (
        CheckConstraint(check_in("kind", TotalKind), name="kind"),
        CheckConstraint(check_in("source", TotalSource), name="source"),
        CheckConstraint(f"value > 0 AND value < {kind_case(TOTAL_LIMITS)}", name="value"),
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    source: Mapped[str] = mapped_column(String(24), primary_key=True)
    value: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    updated_at: Mapped[datetime] = utc_timestamp(default_now=True)  # when `value` last changed
