"""The real HevyClient against the in-process fake_hevy: every endpoint it calls exists there with
the shape the models expect, and a key only ever sees its own account."""

import uuid
from datetime import UTC, datetime

import httpx
import pytest
from pydantic import SecretStr

from fake_hevy.state import FakeHevyState
from fake_strava.clock import FakeClock
from tests.support.hevy import fake_backed_client
from trainsync.core.settings import Settings
from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.errors import HevyNotFound, HevyUnauthorized
from trainsync.integrations.hevy.models import (
    DeletedWorkoutEvent,
    NewExerciseTemplate,
    RepRange,
    RoutineDraft,
    RoutineDraftExercise,
    RoutineDraftSet,
    UpdatedWorkoutEvent,
)

KEY_1 = SecretStr("fake-hevy-key-1")
KEY_2 = SecretStr("fake-hevy-key-2")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@pytest.fixture
def client(
    fake_hevy_client: httpx.AsyncClient, settings: Settings, fake_clock: FakeClock
) -> HevyClient:
    return fake_backed_client(fake_hevy_client, settings, clock=fake_clock.now)


async def test_client_reads_every_endpoint_of_the_fake(
    client: HevyClient, fake_hevy: FakeHevyState
) -> None:
    account = fake_hevy.accounts["fake-hevy-key-1"]
    user = await client.user_info(KEY_1)
    assert user.id == account.id

    assert await client.workout_count(KEY_1) == len(account.workouts)
    workout_id = next(iter(account.workouts))
    assert (await client.workout(KEY_1, workout_id)).id == workout_id
    with pytest.raises(HevyNotFound):
        await client.workout(KEY_1, "no-such-workout")

    events = await client.workout_events(KEY_1, EPOCH)
    assert len(events.events) == 10

    templates = await client.exercise_templates(KEY_1)
    assert any(t.is_custom for t in templates.exercise_templates)
    template_id = await client.create_exercise_template(
        KEY_1,
        NewExerciseTemplate(
            title="Cable Fly",
            exercise_type="weight_reps",
            equipment_category="machine",
            muscle_group="chest",
        ),
    )
    assert str(uuid.UUID(template_id)) == template_id  # read from the bare-text answer
    templates = await client.exercise_templates(KEY_1)
    assert template_id in {t.id for t in templates.exercise_templates}

    folder = await client.create_routine_folder(KEY_1, "trainsync")
    folders = await client.routine_folders(KEY_1)
    assert folder.id in {f.id for f in folders.routine_folders}

    draft = RoutineDraft(
        title="Day A",
        folder_id=folder.id,
        exercises=[
            RoutineDraftExercise(
                exercise_template_id=template_id,
                sets=[RoutineDraftSet(weight_kg=20, rep_range=RepRange(start=8, end=12))],
            )
        ],
    )
    routine = await client.create_routine(KEY_1, draft)
    assert routine.exercises[0].sets[0].rep_range == RepRange(start=8, end=12)
    renamed = draft.model_copy(update={"title": "B"})
    updated = await client.update_routine(KEY_1, routine.id, renamed)
    assert (updated.id, updated.title) == (routine.id, "B")
    routines = await client.routines(KEY_1)
    assert routine.id in {r.id for r in routines.routines}

    measurements = await client.body_measurements(KEY_1)
    assert measurements.body_measurements
    assert measurements.page_count > 1


async def test_client_pages_the_events_feed_to_the_end(
    client: HevyClient, fake_hevy: FakeHevyState
) -> None:
    account = fake_hevy.accounts["fake-hevy-key-1"]
    updated: list[str] = []
    deleted: list[str] = []
    page = await client.workout_events(KEY_1, EPOCH)
    while True:
        for event in page.events:
            if isinstance(event, UpdatedWorkoutEvent):
                updated.append(event.workout.id)
            else:
                assert isinstance(event, DeletedWorkoutEvent)
                deleted.append(event.id)
        if page.page >= page.page_count:
            break
        page = await client.workout_events(KEY_1, EPOCH, page=page.page + 1)
    assert sorted(updated) == sorted(account.workouts)
    assert deleted == list(account.deleted)


async def test_unknown_key_is_unauthorized(client: HevyClient) -> None:
    with pytest.raises(HevyUnauthorized):
        await client.user_info(SecretStr("fake-hevy-key-99"))


async def test_two_keys_see_two_accounts(client: HevyClient, fake_hevy: FakeHevyState) -> None:
    first, second = await client.user_info(KEY_1), await client.user_info(KEY_2)
    assert first.id != second.id
    own = fake_hevy.accounts["fake-hevy-key-2"]
    other_workout = next(iter(own.workouts))
    assert (await client.workout(KEY_2, other_workout)).id == other_workout
    with pytest.raises(HevyNotFound):
        await client.workout(KEY_1, other_workout)
