"""Runtime configuration for fake_hevy (env prefix `FAKE_HEVY_`)."""

from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class FakeHevyConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FAKE_HEVY_", extra="ignore")

    latency_ms: int = Field(default=0, ge=0)
    # Share of /v1 requests answered with a 5xx instead.
    error_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    # Requests per 5-minute window, counted from the first request of a window, as Hevy does.
    rate_limit_per_5min: int = Field(default=1000, ge=0)
    accounts: int = Field(default=2, ge=1)
    seed_workouts: int = Field(default=40, ge=0)
    rng_seed: int = 42
    # The order of `GET /v1/body_measurements` by date. Hevy's own order is not known (ADR 0040):
    # a test sets the one it needs, and nothing reads this as Hevy's (P9.16).
    body_order: Literal["newest_first", "oldest_first"] = "newest_first"
