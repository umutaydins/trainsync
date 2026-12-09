"""P9.11, acceptance 1: every client method sends the documented request and parses the
documented answer into its model, and still parses it when Hevy adds a field (which is kept)."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta, timezone

import httpx
import pytest
import respx

from tests.support.hevy import (
    API,
    CUSTOM_TEMPLATE_ID,
    DELETED_WORKOUT_ID,
    EXTRA_FIELD,
    EXTRA_VALUE,
    FOLDER_ID,
    KEY,
    ROUTINE_ID,
    TEMPLATE_ID,
    USER_ID,
    WORKOUT_ID,
    Json,
    created_template_json,
    events_json,
    folder_json,
    folders_json,
    make_client,
    measurements_json,
    routine_response_json,
    routines_json,
    templates_json,
    user_info_json,
    workout_count_json,
    workout_json,
)
from trainsync.core.settings import Settings
from trainsync.integrations.hevy.errors import HevyBadResponse
from trainsync.integrations.hevy.models import (
    DeletedWorkoutEvent,
    HevyModel,
    NewExerciseTemplate,
    RepRange,
    RoutineDraft,
    RoutineDraftExercise,
    RoutineDraftSet,
    UpdatedWorkoutEvent,
)

VARIANTS = ["documented", "extra-field"]


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


@pytest.fixture(params=VARIANTS)
def extra(request: pytest.FixtureRequest) -> bool:
    """`True` for the run where Hevy's answer carries a field the document does not name."""
    return bool(request.param == "extra-field")


def answer(body: Json, extra: bool, *inner: str | int) -> Json:
    """`body`, plus the extra field at the top and in the object at `inner` when `extra`."""
    if not extra:
        return body
    body[EXTRA_FIELD] = EXTRA_VALUE
    target: object = body
    for step in inner:
        target = target[step]  # type: ignore[index]
    assert isinstance(target, dict)
    target[EXTRA_FIELD] = EXTRA_VALUE
    return body


def assert_kept(model: HevyModel, extra: bool) -> None:
    assert model.model_extra == ({EXTRA_FIELD: EXTRA_VALUE} if extra else {})


def query(route: respx.Route) -> dict[str, str]:
    return dict(route.calls.last.request.url.params)


def sent_json(route: respx.Route) -> object:
    return json.loads(route.calls.last.request.content)


def draft() -> RoutineDraft:
    return RoutineDraft(
        title="Day A",
        folder_id=FOLDER_ID,
        exercises=[
            RoutineDraftExercise(
                exercise_template_id=TEMPLATE_ID,
                rest_seconds=120,
                sets=[
                    RoutineDraftSet(type="warmup", weight_kg=40, reps=10),
                    RoutineDraftSet(weight_kg=80, rep_range=RepRange(start=6, end=8)),
                ],
            )
        ],
    )


DRAFT_JSON = {
    "title": "Day A",
    "folder_id": FOLDER_ID,
    "exercises": [
        {
            "exercise_template_id": TEMPLATE_ID,
            "rest_seconds": 120,
            "sets": [
                {"type": "warmup", "weight_kg": 40.0, "reps": 10},
                {"type": "normal", "weight_kg": 80.0, "rep_range": {"start": 6, "end": 8}},
            ],
        }
    ],
}


@respx.mock
async def test_user_info_parses(http: httpx.AsyncClient, settings: Settings, extra: bool) -> None:
    route = respx.get(f"{API}/v1/user/info").mock(
        return_value=httpx.Response(200, json=answer(user_info_json(), extra, "data"))
    )
    user = await make_client(http, settings).user_info(KEY)
    assert route.calls.last.request.method == "GET"
    assert query(route) == {}
    assert user.id == USER_ID
    assert user.username == "test_lifter"
    assert user.is_pro is True
    assert_kept(user, extra)


@respx.mock
async def test_workout_events_parses(
    http: httpx.AsyncClient, settings: Settings, extra: bool
) -> None:
    route = respx.get(f"{API}/v1/workouts/events").mock(
        return_value=httpx.Response(200, json=answer(events_json(), extra, "events", 0, "workout"))
    )
    since = datetime(2026, 10, 1, 8, 30, 15, 999_000, tzinfo=timezone(timedelta(hours=3)))
    page = await make_client(http, settings).workout_events(KEY, since, page=2)
    assert query(route) == {"page": "2", "pageSize": "10", "since": "2026-10-01T05:30:15Z"}
    assert (page.page, page.page_count) == (1, 3)
    updated, deleted = page.events
    assert isinstance(updated, UpdatedWorkoutEvent)
    assert updated.workout.id == WORKOUT_ID
    assert updated.workout.exercises[0].sets[1].weight_kg == 82.5
    assert isinstance(deleted, DeletedWorkoutEvent)
    assert deleted.id == DELETED_WORKOUT_ID
    assert deleted.deleted_at == datetime(2026, 10, 15, 9, 30, tzinfo=UTC)
    assert_kept(page, extra)
    assert_kept(updated.workout, extra)
    assert (EXTRA_FIELD in updated.workout.raw()) is extra


@respx.mock
async def test_workout_parses(http: httpx.AsyncClient, settings: Settings, extra: bool) -> None:
    route = respx.get(f"{API}/v1/workouts/{WORKOUT_ID}").mock(
        return_value=httpx.Response(200, json=answer(workout_json(), extra, "exercises", 0))
    )
    workout = await make_client(http, settings).workout(KEY, WORKOUT_ID, priority="high")
    assert route.calls.last.request.method == "GET"
    assert query(route) == {}
    assert workout.routine_id == ROUTINE_ID
    assert workout.start_time == datetime(2026, 10, 16, 17, 0, tzinfo=UTC)
    bench, plank = workout.exercises
    assert [(s.type, s.weight_kg, s.reps) for s in bench.sets] == [
        ("warmup", 40, 10),
        ("normal", 82.5, 6),
    ]
    assert bench.sets[1].rpe == 8.5
    assert (plank.superset_id, plank.exercise_template_id) == (0, CUSTOM_TEMPLATE_ID)
    assert plank.sets[0].duration_seconds == 60
    assert_kept(workout, extra)
    assert_kept(bench, extra)
    raw = workout.raw()
    assert raw["start_time"] == "2026-10-16T17:00:00Z"
    assert set(raw) == set(workout_json()) | ({EXTRA_FIELD} if extra else set())


@respx.mock
async def test_workout_count_parses(
    http: httpx.AsyncClient, settings: Settings, extra: bool
) -> None:
    route = respx.get(f"{API}/v1/workouts/count").mock(
        return_value=httpx.Response(200, json=answer(workout_count_json(), extra))
    )
    assert await make_client(http, settings).workout_count(KEY) == 42
    assert query(route) == {}


@respx.mock
async def test_exercise_templates_parses(
    http: httpx.AsyncClient, settings: Settings, extra: bool
) -> None:
    route = respx.get(f"{API}/v1/exercise_templates").mock(
        return_value=httpx.Response(
            200, json=answer(templates_json(), extra, "exercise_templates", 0)
        )
    )
    page = await make_client(http, settings).exercise_templates(KEY, page=2)
    assert query(route) == {"page": "2", "pageSize": "100"}
    builtin, custom = page.exercise_templates
    assert (builtin.id, builtin.type, builtin.is_custom) == (TEMPLATE_ID, "weight_reps", False)
    assert builtin.secondary_muscle_groups == ["triceps", "shoulders"]
    assert (custom.id, custom.is_custom) == (CUSTOM_TEMPLATE_ID, True)
    assert_kept(page, extra)
    assert_kept(builtin, extra)


@respx.mock
async def test_create_exercise_template_parses(
    http: httpx.AsyncClient, settings: Settings, extra: bool
) -> None:
    route = respx.post(f"{API}/v1/exercise_templates").mock(
        return_value=httpx.Response(200, json=answer(created_template_json(), extra))
    )
    template = NewExerciseTemplate(
        title="Landmine Press",
        exercise_type="weight_reps",
        equipment_category="other",
        muscle_group="shoulders",
        other_muscles=["triceps"],
    )
    assert await make_client(http, settings).create_exercise_template(KEY, template) == "123"
    assert sent_json(route) == {
        "exercise": {
            "title": "Landmine Press",
            "exercise_type": "weight_reps",
            "equipment_category": "other",
            "muscle_group": "shoulders",
            "other_muscles": ["triceps"],
        }
    }


@respx.mock
async def test_routines_parses(http: httpx.AsyncClient, settings: Settings, extra: bool) -> None:
    route = respx.get(f"{API}/v1/routines").mock(
        return_value=httpx.Response(
            200, json=answer(routines_json(), extra, "routines", 0, "exercises", 0, "sets", 0)
        )
    )
    page = await make_client(http, settings).routines(KEY, page=3)
    assert query(route) == {"page": "3", "pageSize": "10"}
    (routine,) = page.routines
    assert (routine.id, routine.folder_id) == (ROUTINE_ID, FOLDER_ID)
    first_set = routine.exercises[0].sets[0]
    assert first_set.rep_range == RepRange(start=6, end=8)
    assert routine.exercises[0].rest_seconds == 120
    assert_kept(page, extra)
    assert_kept(first_set, extra)


@respx.mock
async def test_create_routine_parses(
    http: httpx.AsyncClient, settings: Settings, extra: bool
) -> None:
    route = respx.post(f"{API}/v1/routines").mock(
        return_value=httpx.Response(201, json=answer(routine_response_json(), extra, "routine"))
    )
    routine = await make_client(http, settings).create_routine(KEY, draft())
    assert sent_json(route) == {"routine": DRAFT_JSON}
    assert routine.id == ROUTINE_ID
    assert_kept(routine, extra)


@respx.mock
async def test_update_routine_parses(
    http: httpx.AsyncClient, settings: Settings, extra: bool
) -> None:
    route = respx.put(f"{API}/v1/routines/{ROUTINE_ID}").mock(
        return_value=httpx.Response(200, json=answer(routine_response_json(), extra, "routine"))
    )
    routine = await make_client(http, settings).update_routine(KEY, ROUTINE_ID, draft())
    assert sent_json(route) == {"routine": DRAFT_JSON}
    assert routine.title == "Day A"
    assert_kept(routine, extra)


@respx.mock
async def test_routine_folders_parses(
    http: httpx.AsyncClient, settings: Settings, extra: bool
) -> None:
    route = respx.get(f"{API}/v1/routine_folders").mock(
        return_value=httpx.Response(200, json=answer(folders_json(), extra, "routine_folders", 0))
    )
    page = await make_client(http, settings).routine_folders(KEY)
    assert query(route) == {"page": "1", "pageSize": "10"}
    (folder,) = page.routine_folders
    assert (folder.id, folder.title) == (FOLDER_ID, "trainsync")
    assert_kept(folder, extra)


@respx.mock
async def test_create_routine_folder_parses(
    http: httpx.AsyncClient, settings: Settings, extra: bool
) -> None:
    route = respx.post(f"{API}/v1/routine_folders").mock(
        return_value=httpx.Response(201, json=answer(folder_json(), extra))
    )
    folder = await make_client(http, settings).create_routine_folder(KEY, "trainsync")
    assert sent_json(route) == {"routine_folder": {"title": "trainsync"}}
    assert folder.id == FOLDER_ID
    assert_kept(folder, extra)


@respx.mock
async def test_body_measurements_parses(
    http: httpx.AsyncClient, settings: Settings, extra: bool
) -> None:
    route = respx.get(f"{API}/v1/body_measurements").mock(
        return_value=httpx.Response(
            200, json=answer(measurements_json(), extra, "body_measurements", 0)
        )
    )
    page = await make_client(http, settings).body_measurements(KEY, page=2)
    assert query(route) == {"page": "2", "pageSize": "10"}
    (entry,) = page.body_measurements
    assert entry.date == date(2026, 10, 12)
    assert (entry.weight_kg, entry.fat_percent, entry.waist) == (81.4, 17.2, 84.5)
    assert entry.left_thigh is None
    assert_kept(entry, extra)


async def test_events_since_must_be_timezone_aware(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    with pytest.raises(ValueError, match="timezone"):
        await make_client(http, settings).workout_events(KEY, datetime(2026, 10, 1))


# ------------------------------------------- A11: the two forms of a created template's id

NEW_TEMPLATE = NewExerciseTemplate(
    title="Landmine Press",
    exercise_type="weight_reps",
    equipment_category="other",
    muscle_group="shoulders",
)


@respx.mock
async def test_create_exercise_template_reads_a_string_id_in_json(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    respx.post(f"{API}/v1/exercise_templates").mock(
        return_value=httpx.Response(200, json={"id": CUSTOM_TEMPLATE_ID})
    )
    created = await make_client(http, settings).create_exercise_template(KEY, NEW_TEMPLATE)
    assert created == CUSTOM_TEMPLATE_ID


@respx.mock
async def test_create_exercise_template_reads_the_bare_id_as_text(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    """What public reports say Hevy sends: 200, the id as text, `text/html` (F13)."""
    respx.post(f"{API}/v1/exercise_templates").mock(
        return_value=httpx.Response(
            200,
            content=f"  {CUSTOM_TEMPLATE_ID}\r\n".encode(),
            headers={"Content-Type": "text/html; charset=utf-8"},
        )
    )
    created = await make_client(http, settings).create_exercise_template(KEY, NEW_TEMPLATE)
    assert created == CUSTOM_TEMPLATE_ID


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"   ",
        b"x" * 65,
        b"<html>an error page</html>",
        b'{"name": "no-id-here"}',
        b'{"id": true}',
        b"[1, 2]",
    ],
    ids=["empty", "blank", "too-long", "white-space-inside", "json-without-id", "bool", "list"],
)
@respx.mock
async def test_create_exercise_template_refuses_an_answer_without_an_id(
    content: bytes, http: httpx.AsyncClient, settings: Settings
) -> None:
    route = respx.post(f"{API}/v1/exercise_templates").mock(
        return_value=httpx.Response(200, content=content)
    )
    with pytest.raises(HevyBadResponse) as exc_info:
        await make_client(http, settings).create_exercise_template(KEY, NEW_TEMPLATE)
    assert route.call_count == 1
    text = content.decode().strip()
    for shown in (str(exc_info.value), repr(exc_info.value)):
        assert not text or text not in shown


# --------------------------------------------------------------- A12: the events feed


@respx.mock
async def test_events_page_without_events_is_an_empty_page(
    http: httpx.AsyncClient, settings: Settings
) -> None:
    respx.get(f"{API}/v1/workouts/events").mock(
        return_value=httpx.Response(200, json={"page": 1, "page_count": 1})
    )
    page = await make_client(http, settings).workout_events(KEY, datetime(2026, 10, 1, tzinfo=UTC))
    assert page.events == []


@respx.mock
async def test_since_is_sent_on_every_page(http: httpx.AsyncClient, settings: Settings) -> None:
    route = respx.get(f"{API}/v1/workouts/events").mock(
        return_value=httpx.Response(200, json=events_json())
    )
    client = make_client(http, settings)
    since = datetime(2026, 10, 1, 6, 0, tzinfo=UTC)
    for page in (1, 2, 3):
        await client.workout_events(KEY, since, page=page)
    sent = [dict(call.request.url.params) for call in route.calls]
    assert [params["page"] for params in sent] == ["1", "2", "3"]
    assert {params["since"] for params in sent} == {"2026-10-01T06:00:00Z"}
