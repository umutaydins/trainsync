"""The five Hevy settings of P9.11: off by default, and a budget that stays within Hevy's limit.
The three of the workout import (P9.14), the two of the webhook (P9.15) and the body read's
(P9.16), with their bounds."""

import pytest
from pydantic import ValidationError

from tests.conftest import make_settings


def test_defaults() -> None:
    settings = make_settings()
    assert settings.hevy_enabled is False
    assert settings.hevy_api_base_url == "https://api.hevyapp.com"
    assert settings.hevy_requests_per_5min == 600
    assert settings.hevy_breaker_failure_threshold == 5
    assert settings.hevy_breaker_cooldown_s == 30.0


def test_environment_sets_them(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HEVY_ENABLED", "true")
    monkeypatch.setenv("HEVY_API_BASE_URL", "http://fake-hevy:8002")
    monkeypatch.setenv("HEVY_REQUESTS_PER_5MIN", "300")
    settings = make_settings()
    assert settings.hevy_enabled is True
    assert settings.hevy_api_base_url == "http://fake-hevy:8002"
    assert settings.hevy_requests_per_5min == 300


@pytest.mark.parametrize("value", [1, 1000])
def test_requests_per_5min_accepts_its_bounds(value: int) -> None:
    assert make_settings(hevy_requests_per_5min=value).hevy_requests_per_5min == value


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("hevy_requests_per_5min", 0),
        ("hevy_requests_per_5min", 1001),
        ("hevy_breaker_failure_threshold", 0),
        ("hevy_breaker_cooldown_s", 0),
        # The workout import (P9.14).
        ("hevy_backfill_pages_per_job", 0),
        ("hevy_backfill_pages_per_job", 1001),
        ("hevy_sync_interval_minutes", 4),
        ("hevy_sync_interval_minutes", 1441),
        ("hevy_events_overlap_minutes", 0),
        ("hevy_events_overlap_minutes", 1441),
        # The webhook's summary and the match with Strava (P9.15).
        ("hevy_summary_max_age_minutes", 0),
        ("hevy_summary_max_age_minutes", 1441),
        ("hevy_strava_match_minutes", 0),
        ("hevy_strava_match_minutes", 181),
        # The body measurement read (P9.16).
        ("hevy_body_pages", 0),
        ("hevy_body_pages", 1001),
    ],
)
def test_out_of_bounds_is_refused(name: str, value: int) -> None:
    with pytest.raises(ValidationError, match=name):
        make_settings(**{name: value})


def test_workout_import_defaults() -> None:
    """P9.14: 20 pages per import job, a sync every 15 minutes, an overlap of 60 minutes."""
    settings = make_settings()
    assert settings.hevy_backfill_pages_per_job == 20
    assert settings.hevy_sync_interval_minutes == 15
    assert settings.hevy_events_overlap_minutes == 60


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("hevy_backfill_pages_per_job", 1),
        ("hevy_backfill_pages_per_job", 1000),
        ("hevy_sync_interval_minutes", 5),
        ("hevy_sync_interval_minutes", 1440),
        ("hevy_events_overlap_minutes", 1),
        ("hevy_events_overlap_minutes", 1440),
    ],
)
def test_workout_import_settings_accept_their_bounds(name: str, value: int) -> None:
    assert getattr(make_settings(**{name: value}), name) == value


def test_webhook_settings_defaults() -> None:
    """P9.15: a summary for a workout the sync brings that ended less than 90 minutes ago; a Hevy
    workout and a Strava strength activity at most 20 minutes apart are one session."""
    settings = make_settings()
    assert settings.hevy_summary_max_age_minutes == 90
    assert settings.hevy_strava_match_minutes == 20


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("hevy_summary_max_age_minutes", 1),
        ("hevy_summary_max_age_minutes", 1440),
        ("hevy_strava_match_minutes", 1),
        ("hevy_strava_match_minutes", 180),
    ],
)
def test_webhook_settings_accept_their_bounds(name: str, value: int) -> None:
    assert getattr(make_settings(**{name: value}), name) == value


def test_body_pages_default_and_bounds() -> None:
    """P9.16: a daily body read takes the newest 3 pages while Hevy lists them newest first;
    1000 makes every run read every page."""
    assert make_settings().hevy_body_pages == 3
    assert make_settings(hevy_body_pages=1).hevy_body_pages == 1
    assert make_settings(hevy_body_pages=1000).hevy_body_pages == 1000
