"""P9.5, ADR 0045: when a user's weekly review is due: from Sunday 20:00 in their own time zone to
the end of that day. Pure; December 2026, when Los Angeles is UTC-8."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from trainsync.modules.proposals.review import due

LOS_ANGELES, ISTANBUL = "America/Los_Angeles", "Europe/Istanbul"
TOKYO, KOLKATA = "Asia/Tokyo", "Asia/Kolkata"
SUNDAY = date(2026, 12, 13)


def dec(day: int, hour: int, minute: int = 37) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC)


@pytest.mark.parametrize(
    ("zone", "now", "sunday"),
    [
        pytest.param(LOS_ANGELES, dec(14, 4), SUNDAY, id="Los Angeles, 20:37, Monday in UTC"),
        pytest.param(ISTANBUL, dec(14, 4), None, id="Istanbul then, Monday 07:37"),
        pytest.param(LOS_ANGELES, dec(14, 3), None, id="Los Angeles, 19:37"),
        pytest.param(LOS_ANGELES, dec(13, 4), None, id="Los Angeles, Saturday 20:37"),
        pytest.param(ISTANBUL, dec(13, 17), SUNDAY, id="Istanbul, 20:37"),
        pytest.param(TOKYO, dec(13, 17), None, id="Tokyo then, Monday 02:37"),
        pytest.param(KOLKATA, dec(13, 14), SUNDAY, id="Kolkata, 20:07"),
        pytest.param(ISTANBUL, dec(13, 16, 59), None, id="Istanbul, 19:59"),
        pytest.param(ISTANBUL, dec(13, 17, 0), SUNDAY, id="Istanbul, 20:00"),
        pytest.param(ISTANBUL, dec(13, 20, 59), SUNDAY, id="Istanbul, 23:59"),
        pytest.param(ISTANBUL, dec(13, 21, 0), None, id="Istanbul, midnight"),
        # The clocks went back that morning: 20:37 in the summer's offset is 19:37.
        pytest.param(
            LOS_ANGELES, datetime(2026, 11, 2, 3, 37, tzinfo=UTC), None, id="the hour gone back"
        ),
    ],
)
def test_a_review_is_due_on_sunday_evening_in_the_user_s_zone(
    zone: str, now: datetime, sunday: date | None
) -> None:
    assert due(now, ZoneInfo(zone)) == sunday
