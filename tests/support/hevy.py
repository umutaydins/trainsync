"""Helpers for the Hevy client tests: example bodies with the field names of Hevy's OpenAPI
document (our own values, not copied from it), a manual clock, a recorder of sleeps that is also
a permissive budget, an in-memory budget that decides with the real `decide`, and client
builders (respx-mocked or fake_hevy-backed)."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import httpx
from pydantic import SecretStr

from tests.conftest import FAKE_HEVY_BASE_URL
from trainsync.core.clock import Clock, utc_now
from trainsync.core.settings import Settings
from trainsync.integrations.hevy.budget import Allowance, Priority, decide, window_end, window_start
from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.resilience.retry import RetryPolicy

API = "https://hevy.test"
NOW = datetime(2026, 10, 17, 12, 7, tzinfo=UTC)
KEY = SecretStr("hevy-test-key-a")
OTHER_KEY = SecretStr("hevy-test-key-b")

USER_ID = "6f1c2a4e-3b7d-4c9a-8e21-0d5b9f3a7c11"
WORKOUT_ID = "1e9d7c5b-2a4f-4b6e-9d8c-3f2a1b0c9e87"
DELETED_WORKOUT_ID = "8c7b6a59-4e3d-4c2b-a190-f8e7d6c5b4a3"
ROUTINE_ID = "4d3c2b1a-9f8e-4d7c-b6a5-0e1f2a3b4c5d"
TEMPLATE_ID = "7E3A91C2"
CUSTOM_TEMPLATE_ID = "4b2e8f10-6c3d-4a1b-9e7f-2d5c8a0b3e61"
FOLDER_ID = 4711

# What an "extra field" run adds: a field Hevy might add one day.
EXTRA_FIELD = "field_hevy_added_later"
EXTRA_VALUE = {"kept": True}

Json = dict[str, object]


def user_info_json() -> Json:
    return {
        "data": {
            "id": USER_ID,
            "username": "test_lifter",
            "name": "Test Lifter",
            "url": "https://hevy.test/user/test_lifter",
            "weight_unit": "kg",
            "distance_unit": "kilometers",
            "is_pro": True,
        }
    }


def workout_json(workout_id: str = WORKOUT_ID) -> Json:
    return {
        "id": workout_id,
        "title": "Push Day",
        "routine_id": ROUTINE_ID,
        "description": "Felt strong",
        "start_time": "2026-10-16T17:00:00Z",
        "end_time": "2026-10-16T18:05:00Z",
        "updated_at": "2026-10-16T18:06:30Z",
        "created_at": "2026-10-16T18:06:00Z",
        "exercises": [
            {
                "index": 0,
                "title": "Bench Press (Barbell)",
                "notes": None,
                "exercise_template_id": TEMPLATE_ID,
                "superset_id": None,
                "sets": [
                    {
                        "index": 0,
                        "type": "warmup",
                        "weight_kg": 40,
                        "reps": 10,
                        "distance_meters": None,
                        "duration_seconds": None,
                        "rpe": None,
                        "custom_metric": None,
                    },
                    {
                        "index": 1,
                        "type": "normal",
                        "weight_kg": 82.5,
                        "reps": 6,
                        "distance_meters": None,
                        "duration_seconds": None,
                        "rpe": 8.5,
                        "custom_metric": None,
                    },
                ],
            },
            {
                "index": 1,
                "title": "Plank",
                "notes": "slow breathing",
                "exercise_template_id": CUSTOM_TEMPLATE_ID,
                "superset_id": 0,
                "sets": [
                    {
                        "index": 0,
                        "type": "normal",
                        "weight_kg": None,
                        "reps": None,
                        "distance_meters": None,
                        "duration_seconds": 60,
                        "rpe": None,
                        "custom_metric": None,
                    }
                ],
            },
        ],
    }


def events_json() -> Json:
    return {
        "page": 1,
        "page_count": 3,
        "events": [
            {"type": "updated", "workout": workout_json()},
            {"type": "deleted", "id": DELETED_WORKOUT_ID, "deleted_at": "2026-10-15T09:30:00Z"},
        ],
    }


def workout_count_json() -> Json:
    return {"workout_count": 42}


def templates_json() -> Json:
    return {
        "page": 2,
        "page_count": 4,
        "exercise_templates": [
            {
                "id": TEMPLATE_ID,
                "title": "Bench Press (Barbell)",
                "type": "weight_reps",
                "primary_muscle_group": "chest",
                "secondary_muscle_groups": ["triceps", "shoulders"],
                "equipment": "barbell",
                "is_custom": False,
            },
            {
                "id": CUSTOM_TEMPLATE_ID,
                "title": "Landmine Press",
                "type": "weight_reps",
                "primary_muscle_group": "shoulders",
                "secondary_muscle_groups": [],
                "equipment": "other",
                "is_custom": True,
            },
        ],
    }


def created_template_json() -> Json:
    return {"id": 123}


def routine_json() -> Json:
    return {
        "id": ROUTINE_ID,
        "title": "Day A",
        "folder_id": FOLDER_ID,
        "updated_at": "2026-10-10T08:00:00Z",
        "created_at": "2026-10-01T08:00:00Z",
        "exercises": [
            {
                "index": 0,
                "title": "Bench Press (Barbell)",
                "rest_seconds": 120,
                "notes": None,
                "exercise_template_id": TEMPLATE_ID,
                "superset_id": None,
                "sets": [
                    {
                        "index": 0,
                        "type": "normal",
                        "weight_kg": 80,
                        "reps": None,
                        "rep_range": {"start": 6, "end": 8},
                        "distance_meters": None,
                        "duration_seconds": None,
                        "custom_metric": None,
                    }
                ],
            }
        ],
    }


def routine_response_json() -> Json:
    return {"routine": routine_json()}


def routines_json() -> Json:
    return {"page": 1, "page_count": 1, "routines": [routine_json()]}


def folder_json() -> Json:
    return {
        "id": FOLDER_ID,
        "index": 0,
        "title": "trainsync",
        "updated_at": "2026-10-01T08:00:00Z",
        "created_at": "2026-10-01T08:00:00Z",
    }


def folders_json() -> Json:
    return {"page": 1, "page_count": 1, "routine_folders": [folder_json()]}


def measurements_json() -> Json:
    return {
        "page": 1,
        "page_count": 2,
        "body_measurements": [
            {
                "date": "2026-10-12",
                "weight_kg": 81.4,
                "lean_mass_kg": 66.0,
                "fat_percent": 17.2,
                "neck_cm": 39,
                "waist": 84.5,
                "left_thigh": None,
            }
        ],
    }


@dataclass
class ManualClock:
    now: datetime = NOW

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


@dataclass
class Recorder:
    """Records sleeps and acts as a permissive budget that remembers every closed window."""

    clock: Clock = field(default=lambda: NOW)
    sleeps: list[float] = field(default_factory=list)
    closed: list[datetime] = field(default_factory=list)
    deny: Allowance | None = None

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    async def allow(self, priority: Priority) -> Allowance:
        return self.deny or Allowance(True)

    async def close_window(self) -> datetime:
        retry_at = window_end(self.clock())
        self.closed.append(retry_at)
        return retry_at


@dataclass
class MemoryBudget:
    """`HevyBudget` without Redis: counts per window in memory, decides with the real `decide`."""

    clock: Clock
    limit: int = 600
    used: Counter[datetime] = field(default_factory=Counter)
    closed_until: datetime | None = None

    async def allow(self, priority: Priority) -> Allowance:
        now = self.clock()
        window = window_start(now)
        allowance = decide(self.used[window], self.limit, self.closed_until, priority, now)
        if allowance.allowed:
            self.used[window] += 1
        return allowance

    async def close_window(self) -> datetime:
        self.closed_until = window_end(self.clock())
        return self.closed_until


def make_client(
    http: httpx.AsyncClient,
    settings: Settings,
    *,
    recorder: Recorder | None = None,
    budget: MemoryBudget | Recorder | None = None,
    clock: Clock | None = None,
    policy: RetryPolicy | None = None,
) -> HevyClient:
    """A client against the respx-mocked `API`; sleeps go to the recorder."""
    recorder = recorder or Recorder()
    return HevyClient(
        http,
        settings.model_copy(update={"hevy_api_base_url": API}),
        budget or recorder,
        policy=policy,
        clock=clock or recorder.clock,
        sleep=recorder.sleep,
    )


def fake_backed_client(
    fake_client: httpx.AsyncClient,
    settings: Settings,
    *,
    budget: MemoryBudget | Recorder | None = None,
    clock: Clock = utc_now,
) -> HevyClient:
    """A real HevyClient talking to the in-process fake_hevy."""
    recorder = Recorder(clock=clock)
    return HevyClient(
        fake_client,
        settings.model_copy(update={"hevy_api_base_url": FAKE_HEVY_BASE_URL}),
        budget or recorder,
        clock=clock,
        sleep=recorder.sleep,
    )
