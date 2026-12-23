"""The demo seed (P7.9, ADR 0028) is synthetic: code only, deterministic, no real data.

1. Source: the module imports nothing that can read a file, the network or the environment, and
   calls no such builtin; its text holds no e-mail address, URL or phone-number-like string.
2. Values: every text in the built dataset comes from the module's own constants (or the
   "<time of day> <sport>" activity names), and every date lies in the twelve weeks before today.
3. Sources: the "B" days' workouts are Hevy's, the others the app's (P9.19).
4. The facts the rules make the demo's proposals from (P9.10) move no draw of the generator.
"""

import ast
import hashlib
import inspect
import re
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from trainsync.entrypoints.demo import seed

SOURCE = inspect.getsource(seed)
TREE = ast.parse(SOURCE)
NOW = datetime(2026, 10, 18, 9, 30, tzinfo=UTC)
ZONE = ZoneInfo("Europe/Istanbul")

ALLOWED_IMPORTS = {
    "random",
    "uuid",
    "collections.abc",
    "dataclasses",
    "datetime",
    "decimal",
    "zoneinfo",
    "trainsync.integrations.strava.models",
}
FORBIDDEN_CALLS = {"open", "eval", "exec", "compile", "__import__", "input", "getattr"}


def test_seed_imports_only_pure_modules() -> None:
    imported = set()
    for node in ast.walk(TREE):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    assert imported <= ALLOWED_IMPORTS, imported - ALLOWED_IMPORTS


def test_seed_calls_no_io() -> None:
    names = {
        node.func.id
        for node in ast.walk(TREE)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    attributes = {node.attr for node in ast.walk(TREE) if isinstance(node, ast.Attribute)}
    assert not names & FORBIDDEN_CALLS
    assert not attributes & {"read_text", "read_bytes", "environ", "getenv", "urlopen", "now"}


def test_seed_source_has_no_personal_looking_strings() -> None:
    assert not re.search(r"[\w.+-]+@[\w-]+\.\w+", SOURCE), "e-mail address"
    assert not re.search(r"https?://", SOURCE), "URL"
    assert not re.search(r"\+\d[\d -]{6,}|\(\d{3}\) ?\d{3}", SOURCE), "phone number"


def _texts(value: object) -> set[str]:
    if isinstance(value, str):
        return {value}
    if isinstance(value, (list, tuple, set, frozenset)):
        return set().union(*(_texts(v) for v in value)) if value else set()
    if isinstance(value, dict):
        return _texts(list(value.keys())) | _texts(list(value.values()))
    return set()


def _module_constants() -> set[str]:
    constants: set[str] = set()
    for name, value in vars(seed).items():
        if name.isupper():
            constants |= _texts(value)
    for _, _, exercises in seed.PROGRAM_DAYS:
        constants |= {e.slug for e in exercises}
    return constants


def test_every_text_value_comes_from_the_module_constants() -> None:
    data = seed.build_dataset(NOW, ZONE)
    constants = _module_constants()
    sports = {sport for sport, *_ in seed.CARDIO} | {"Weight Training"}
    activity_name = re.compile(rf"(Morning|Afternoon|Evening) ({'|'.join(sports)})")

    texts = {a.sport_type for a in data.activities}
    texts |= {w.notes for w in data.workouts} | {s.slug for w in data.workouts for s in w.sets}
    texts |= {w.source for w in data.workouts}
    texts |= {c.status for c in data.checkins} | {c.reason_note or "" for c in data.checkins}
    texts |= {f.name for f in data.foods} | {f.food for f in data.food_logs}
    texts |= {f.meal for f in data.food_logs}
    texts |= {kind for kind, _ in data.goals}
    statuses = {"done", "partial", "skipped", "rest", "sick_or_injured"}
    assert texts - constants - statuses - {""} == set()
    assert all(activity_name.fullmatch(a.name) for a in data.activities)
    # Strava JSON beyond the typed fields would be a sign of copied real data.
    assert all(set(a.raw()) == set(type(a).model_fields) for a in data.activities)


def test_dataset_is_deterministic_and_in_the_last_twelve_weeks() -> None:
    first = seed.build_dataset(NOW, ZONE)
    assert first == seed.build_dataset(NOW, ZONE)
    today = NOW.astimezone(ZONE).date()
    start = today - timedelta(weeks=seed.WEEKS)
    assert first.today == today
    assert all(start <= c.date < today for c in first.checkins)
    assert len(first.checkins) == seed.WEEKS * 7
    assert all(start <= d < today for d in first.body_weights)
    assert all(start <= f.date <= today for f in first.food_logs)
    assert {f.meal for f in first.food_logs if f.date == today} == {"breakfast"}
    assert all(a.start_date <= NOW for a in first.activities)
    assert min(a.start_date for a in first.activities).date() >= start - timedelta(days=1)


def test_dataset_is_rich_enough_for_the_dashboard() -> None:
    data = seed.build_dataset(NOW, ZONE)
    last_week = NOW - timedelta(days=7)
    assert len([a for a in data.activities if a.start_date >= last_week]) >= 3
    assert len(data.workouts) >= seed.WEEKS * 3
    assert {c.status for c in data.checkins} >= {"done", "rest", "skipped"}
    assert len({f.date for f in data.food_logs}) >= seed.WEEKS * 6
    # Linked check-ins point at workouts of the dataset; weights trend down.
    workouts = {w.client_id for w in data.workouts}
    assert all(c.workout in workouts for c in data.checkins if c.workout)
    weights = [kg for _, kg in sorted(data.body_weights.items())]
    assert weights[0] > weights[-1] > Decimal(70)


def test_a_later_day_slides_the_window() -> None:
    later = seed.build_dataset(NOW + timedelta(days=1), ZONE)
    assert later.checkins[-1].date == NOW.astimezone(ZONE).date()


def test_the_b_days_are_hevy_workouts_and_the_rest_app_workouts() -> None:
    """P9.19 scope item 6 (ADR 0028, 0040): the workouts of "Upper B" and "Lower B" carry `hevy`,
    so the demo shows the badge; every other workout is `app`. Both kinds are on the history's
    first page of the last weeks."""
    data = seed.build_dataset(NOW, ZONE)
    names = [name for name, _, _ in seed.PROGRAM_DAYS]
    for workout in data.workouts:
        hevy = names[workout.day_index] in {"Upper B", "Lower B"}
        assert workout.source == ("hevy" if hevy else "app"), names[workout.day_index]
    last_two_weeks = [w for w in data.workouts if w.started_at >= NOW - timedelta(weeks=2)]
    assert {w.source for w in last_two_weeks} == {"app", "hevy"}
    hevy_count = sum(w.source == "hevy" for w in data.workouts)
    assert 0 < hevy_count < len(data.workouts)


def _digest(rows: Iterable[object]) -> str:
    return hashlib.sha256("\n".join(map(repr, rows)).encode()).hexdigest()[:16]


def test_the_facts_of_p9_10_move_no_draw() -> None:
    """Goals, body fat and the calorie target are constants (P9.10): every activity, workout,
    check-in, food, food log and body weight is the one the seed gave before them. The digests are
    those of the seed at `ea7914c`; a change that means to move a draw writes them again."""
    data = seed.build_dataset(NOW, ZONE)
    activities = [
        (
            a.id,
            a.name,
            a.sport_type,
            a.start_date,
            a.distance,
            a.moving_time,
            a.elapsed_time,
            a.total_elevation_gain,
            a.average_heartrate,
        )
        for a in data.activities
    ]
    assert {
        "activities": _digest(activities),
        "workouts": _digest(data.workouts),
        "checkins": _digest(data.checkins),
        "foods": _digest(data.foods),
        "food_logs": _digest(data.food_logs),
        "body_weights": _digest(sorted(data.body_weights.items())),
    } == {
        "activities": "5d5fcd45eb1b1380",
        "workouts": "063b715e0385b35e",
        "checkins": "6ca2d009e114b0bc",
        "foods": "da54e5fccf9d1223",
        "food_logs": "6d04db4630500a8f",
        "body_weights": "09e04d26ff92581a",
    }


def test_the_goals_and_the_target_the_rules_propose_from() -> None:
    """P9.10: a weight goal below the trend and a running goal, and a calorie target above what the
    athlete eats, or the weekly review would have nothing to ask."""
    data = seed.build_dataset(NOW, ZONE)
    assert data.goals == (("weight", Decimal(77)), ("running_km", Decimal(15)))
    assert seed.PROFILE_KCAL_TARGET == 2000


def test_a_body_fat_a_week_on_a_day_with_a_weight() -> None:
    """P9.10: on the day of a weight, so that the lean mass can be derived from the two."""
    data = seed.build_dataset(NOW, ZONE)
    first = data.today - timedelta(weeks=seed.WEEKS)
    assert len(data.body_fat) == 12
    assert set(data.body_fat) <= set(data.body_weights)
    assert [(day - first).days // 7 for day in sorted(data.body_fat)] == list(range(12))
    values = [data.body_fat[day] for day in sorted(data.body_fat)]
    assert values[0] > values[-1] > Decimal(15)


def test_the_athlete_starts_before_the_first_session_of_the_twelve_weeks() -> None:
    """P9.10: the program, its version 1 and the goals are dated to this moment. The rules on loads
    count no session before a version, so it stands before every one of them, on the first local
    day."""
    data = seed.build_dataset(NOW, ZONE)
    assert data.started_at.astimezone(ZONE).date() == data.today - timedelta(weeks=seed.WEEKS)
    assert data.started_at < min(w.started_at for w in data.workouts)
    assert data.started_at < min(a.start_date for a in data.activities)
