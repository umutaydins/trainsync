"""The answer of `GET /v1/nutrition/tdee`: the expenditure estimated from the food log and the
weights, with what it was computed from (P9.6, ADR 0046)."""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from trainsync.modules.body.keys import round_value
from trainsync.modules.nutrition.energy import tenth
from trainsync.modules.nutrition.expenditure import TdeeGap, Window, WindowGap, logged_day_kcal
from trainsync.modules.nutrition.schemas.common import optional_float
from trainsync.modules.nutrition.tdee import Expenditure


class TdeeStatus(StrEnum):
    OK = "ok"
    INSUFFICIENT_DATA = "insufficient_data"


# Male, born 1991, 180 cm, a trend weight of 80.00 kg on Saturday 2026-12-12, food logged since
# 2026-11-08, so the oldest window holds 14 days and the others 21.
# BMR            10 x 80 + 6.25 x 180 - 5 x 35 + 5 = 1755.0; a logged day: 0.8 x 1755 = 1404.0
# the windows    intake - change x 1100 (7700 kcal per kg over 7 days):
#                2290 + 0.10 x 1100 = 2400, 2330 + 0.20 x 1100 = 2550,
#                2345 + 0.05 x 1100 = 2400, 2480 + 0.20 x 1100 = 2700
# the estimate   from the oldest on, each new window one third: (2 x 2700 + 2400) / 3 = 2600,
#                (2 x 2600 + 2550) / 3 = 2583.33, (2 x 2583.33 + 2400) / 3 = 2522.2
# its range      1.2 x 1755 = 2106 to 2.5 x 1755 = 4387.5
# logged days    80 % of 21 is 16.8 and of 14 is 11.2, so 17 and 12 are enough
LATEST_WINDOW_EXAMPLE: dict[str, Any] = {
    "first_day": "2026-11-22",
    "last_day": "2026-12-12",
    "days": 21,
    "logged_days": 19,
    "partly_logged_days": 1,
    "weights": 10,
    "mean_intake_kcal": 2290.0,
    "weight_change_kg_per_week": -0.1,
    "tdee_kcal": 2400.0,
}
# 16 logged days of 21 are 76 %, with the other five spread so that no shorter window has 80 %.
GAP_WINDOW_EXAMPLE: dict[str, Any] = {
    "first_day": "2026-11-22",
    "last_day": "2026-12-12",
    "days": 21,
    "logged_days": 16,
    "partly_logged_days": 5,
    "weights": 10,
    "gap": "not_enough_logged_days",
}
TDEE_EXAMPLE: dict[str, Any] = {
    "status": "ok",
    "as_of": "2026-12-12",
    "tdee_kcal": 2522.2,
    "bmr_kcal": 1755.0,
    "trend_kg": 80.0,
    "logged_day_kcal": 1404.0,
    "windows": [
        LATEST_WINDOW_EXAMPLE,
        {
            "first_day": "2026-11-15",
            "last_day": "2026-12-05",
            "days": 21,
            "logged_days": 19,
            "partly_logged_days": 2,
            "weights": 10,
            "mean_intake_kcal": 2330.0,
            "weight_change_kg_per_week": -0.2,
            "tdee_kcal": 2550.0,
        },
        {
            "first_day": "2026-11-08",
            "last_day": "2026-11-28",
            "days": 21,
            "logged_days": 20,
            "partly_logged_days": 1,
            "weights": 10,
            "mean_intake_kcal": 2345.0,
            "weight_change_kg_per_week": -0.05,
            "tdee_kcal": 2400.0,
        },
        {
            "first_day": "2026-11-08",
            "last_day": "2026-11-21",
            "days": 14,
            "logged_days": 13,
            "partly_logged_days": 1,
            "weights": 7,
            "mean_intake_kcal": 2480.0,
            "weight_change_kg_per_week": -0.2,
            "tdee_kcal": 2700.0,
        },
    ],
}
NO_PROFILE_EXAMPLE: dict[str, Any] = {
    "status": "insufficient_data",
    "gap": "no_profile",
    "as_of": "2026-12-12",
    "windows": [],
}


class TdeeWindowOut(BaseModel):
    """14 to 21 days in a row. One with a `gap` has no intake, no weight change and no estimate. It
    is shown with 21 days when no length has enough logged days, and at the longest length that has
    them when only weights are missing."""

    model_config = ConfigDict(
        json_schema_extra={"examples": [LATEST_WINDOW_EXAMPLE, GAP_WINDOW_EXAMPLE]}
    )

    first_day: date
    last_day: date
    days: int = Field(
        description="14 to 21: the longest that begins with a logged day and has enough logged "
        "days; 21 when no length has"
    )
    logged_days: int = Field(description="Days whose entries reach `logged_day_kcal`")
    partly_logged_days: int = Field(
        description="Days with entries below `logged_day_kcal`; the mean leaves them out"
    )
    weights: int = Field(description="Days with a weight")
    mean_intake_kcal: float | None = Field(
        default=None, description="Over the logged days, in kcal a day"
    )
    weight_change_kg_per_week: float | None = Field(
        default=None,
        description="The median of the slopes between every two daily weights, rounded to 0.01; "
        "negative for a loss",
    )
    tdee_kcal: float | None = Field(
        default=None,
        description="`mean_intake_kcal` minus 1100 kcal a day per kg a week of the unrounded slope "
        "(7700 kcal per kg)",
    )
    gap: WindowGap | None = Field(
        default=None,
        description="`not_enough_logged_days`: fewer than 80 % of the days; `not_enough_weights`: "
        "fewer than six, or fewer than twelve days from the first to the last; null for a window "
        "that has both",
    )

    @classmethod
    def from_window(cls, window: Window) -> "TdeeWindowOut":
        per_day = window.kg_per_day
        return cls(
            first_day=window.first_day,
            last_day=window.last_day,
            days=window.days,
            logged_days=window.logged_days,
            partly_logged_days=window.partly_logged_days,
            weights=window.weights,
            mean_intake_kcal=_tenth(window.mean_intake),
            # `+ 0`: a small loss rounds to -0.00, which would be answered as -0.0.
            weight_change_kg_per_week=None
            if per_day is None
            else float(round_value(per_day * 7) + 0),
            tdee_kcal=_tenth(window.tdee),
            gap=window.gap,
        )


class TdeeOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [TDEE_EXAMPLE, NO_PROFILE_EXAMPLE]})

    status: TdeeStatus
    gap: TdeeGap | None = Field(
        default=None,
        description="Null with `ok`. `no_profile`: no nutrition profile; `no_body_weight`: no "
        "weight up to `as_of`; `not_enough_logged_days`, `not_enough_weights`: the latest window's "
        "`gap`; `out_of_range`: the smoothed number lies outside 1.2 to 2.5 times `bmr_kcal`",
    )
    as_of: date = Field(
        description="The last day it counts: yesterday in your time zone, because today's log is "
        "still open"
    )
    tdee_kcal: float | None = Field(
        default=None,
        description="The estimated daily expenditure, smoothed over the windows; null unless `ok`",
    )
    bmr_kcal: float | None = Field(
        default=None,
        description="The estimated BMR (Mifflin-St Jeor) on `as_of`, from the trend weight",
    )
    trend_kg: float | None = Field(default=None, description="The trend weight on `as_of`")
    logged_day_kcal: float | None = Field(
        default=None,
        description="What a day's entries reach for the day to count as logged: 80 % of `bmr_kcal`",
    )
    windows: list[TdeeWindowOut] = Field(
        description="Up to four, the latest first, each ending a week before the one above it; "
        "empty without a profile or a weight"
    )

    @classmethod
    def from_expenditure(cls, found: Expenditure) -> "TdeeOut":
        estimate = found.estimate
        return cls(
            status=TdeeStatus.OK if estimate.gap is None else TdeeStatus.INSUFFICIENT_DATA,
            gap=estimate.gap,
            as_of=found.as_of,
            tdee_kcal=optional_float(estimate.tdee),
            bmr_kcal=optional_float(found.bmr),
            trend_kg=optional_float(found.trend),
            logged_day_kcal=None if found.bmr is None else float(logged_day_kcal(found.bmr)),
            windows=[TdeeWindowOut.from_window(w) for w in estimate.windows],
        )


def _tenth(value: Decimal | None) -> float | None:
    return None if value is None else float(tenth(value))
