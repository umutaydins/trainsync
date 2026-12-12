"""Body measurements: one row per sample of a kind, unique per user by its dedup key (ADR 0042)."""

from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import BigInteger, CheckConstraint, Index, Numeric, String, UniqueConstraint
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
    APPLE_HEALTH = "apple_health"  # the Shortcut (P9.2, not built yet)
    APPLE_HEALTH_EXPORT = "apple_health_export"  # the export file (P9.3, not built yet)
    CHECKIN = "checkin"  # the check-in's `body_weight_kg`
    HEVY = "hevy"  # Hevy's body measurements, one per kind and date (P9.16, not built yet)


# One unit per kind: the server never converts.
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
