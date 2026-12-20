"""What Apple Health calls a kind and the units it has, to the kind and unit trainsync stores
(P9.2, ADR 0049). The one place for it: the Shortcut's lines are read by `KIND_NAMES` and `UNITS`,
the export file of the Health app (P9.3, ADR 0050) by `EXPORT_TYPES` and `EXPORT_UNITS`.

The Shortcut's units are openGym's list, the only evidence there is
(`docs/research/ios-shortcuts-health-samples.md`, point 2). The export's are those of
`docs/research/apple-health-export-file.md`, point 2 and Implication 5.
"""

from collections.abc import Mapping
from decimal import Context, Decimal

from trainsync.modules.body.models import KIND_LIMITS, TOTAL_LIMITS, MeasurementKind, TotalKind

type Kind = MeasurementKind | TotalKind

# In lower case: the words the guide is to have written, and Apple's English names. No Turkish one:
# nobody has shown what a phone in Turkish sends.
KIND_NAMES: dict[str, Kind] = {
    "weight": MeasurementKind.WEIGHT,
    "body mass": MeasurementKind.WEIGHT,
    "body fat percentage": MeasurementKind.BODY_FAT_PCT,
    "lean body mass": MeasurementKind.LEAN_MASS_KG,
    "height": MeasurementKind.HEIGHT_CM,
    "resting heart rate": MeasurementKind.RESTING_HR,
    "steps": TotalKind.STEPS,
    "active energy": TotalKind.ACTIVE_KCAL,
    "active calories": TotalKind.ACTIVE_KCAL,
}

ONE = Decimal(1)
HUNDRED = Decimal(100)
MASSES: dict[str, Decimal] = {
    "kg": ONE,
    "lb": Decimal("0.45359237"),
    "st": Decimal("6.35029318"),
}
# 4.184 kJ are a kcal. With more digits than a product keeps, or 41.81908 kJ, which are 9.995 kcal,
# would come out below that and round down.
KCAL_PER_KJ = Context(prec=50).divide(ONE, Decimal("4.184"))
# In lower case: how much of the stored unit (kg, cm, kcal) one of each is. A kind that is missing
# here has one unit on every phone, so its unit is not read: nobody has shown its name in Turkish.
UNITS: dict[Kind, Mapping[str, Decimal]] = {
    MeasurementKind.WEIGHT: MASSES,
    MeasurementKind.LEAN_MASS_KG: MASSES,
    MeasurementKind.HEIGHT_CM: {
        "cm": ONE,
        "m": HUNDRED,
        "in": Decimal("2.54"),
        "ft": Decimal("30.48"),
    },
    TotalKind.ACTIVE_KCAL: {"kcal": ONE, "kj": KCAL_PER_KJ},
}


# The type of a `Record` of the export file, to its kind: the seven that are read. A record of
# another type counts nowhere.
EXPORT_TYPES: dict[str, Kind] = {
    "HKQuantityTypeIdentifierBodyMass": MeasurementKind.WEIGHT,
    "HKQuantityTypeIdentifierBodyFatPercentage": MeasurementKind.BODY_FAT_PCT,
    "HKQuantityTypeIdentifierLeanBodyMass": MeasurementKind.LEAN_MASS_KG,
    "HKQuantityTypeIdentifierHeight": MeasurementKind.HEIGHT_CM,
    "HKQuantityTypeIdentifierRestingHeartRate": MeasurementKind.RESTING_HR,
    "HKQuantityTypeIdentifierStepCount": TotalKind.STEPS,
    "HKQuantityTypeIdentifierActiveEnergyBurned": TotalKind.ACTIVE_KCAL,
}
# Per kind, the units as the export file writes them, case kept, to how much of the stored unit
# one of each is. `Cal` is the large calorie, 1 kcal; `cal` is not here and is never taken for it.
# A body fat is always a share of the body (0.221 for 22.1 %). Any other unit is left out, never
# guessed.
EXPORT_UNITS: dict[Kind, Mapping[str, Decimal]] = {
    MeasurementKind.WEIGHT: MASSES,
    MeasurementKind.BODY_FAT_PCT: {"%": HUNDRED},
    MeasurementKind.LEAN_MASS_KG: MASSES,
    MeasurementKind.HEIGHT_CM: UNITS[MeasurementKind.HEIGHT_CM],
    MeasurementKind.RESTING_HR: {"count/min": ONE},
    TotalKind.STEPS: {"count": ONE},
    TotalKind.ACTIVE_KCAL: {"Cal": ONE, "kcal": ONE, "kJ": KCAL_PER_KJ},
}


def kind_named(name: str) -> Kind | None:
    return KIND_NAMES.get(name.strip().casefold())


def limit_of(kind: Kind) -> int:
    """The exclusive upper bound of a stored value of `kind`."""
    return KIND_LIMITS[kind] if isinstance(kind, MeasurementKind) else TOTAL_LIMITS[kind]


def in_stored_unit(kind: Kind, number: Decimal, unit: str) -> Decimal:
    """`number` of `unit`, not rounded, in the unit `kind` is stored in. `unit` is one of the
    kind's `UNITS`, where it has any. A body fat up to 1 is a share of the body: nobody has 1 %."""
    if kind is MeasurementKind.BODY_FAT_PCT:
        return number * HUNDRED if number <= ONE else number
    return number * UNITS[kind][unit] if kind in UNITS else number
