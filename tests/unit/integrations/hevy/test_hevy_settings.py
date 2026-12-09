"""The five Hevy settings of P9.11: off by default, and a budget that stays within Hevy's limit."""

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
    ],
)
def test_out_of_bounds_is_refused(name: str, value: int) -> None:
    with pytest.raises(ValidationError, match=name):
        make_settings(**{name: value})
