"""P9.5, ADR 0045 (A1, A20 and A21 of docs/log/P9.5-brief.md): the start weight an approved
proposal set is the next session's weight at that place of the program, once.

Two users throughout (ADR 0035): Bob has Alice's program and her sessions, and what she does leaves
his suggestions as they were. Versions are dated by hand, the 13th the day of the approval."""

import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import event, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.support.accounts import OWNER_ID, Account, create_user, signed_in
from tests.support.proposals import add_proposal
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.training.engine_weights import PROPOSING
from trainsync.modules.training.models import ChangeSource, ProgramVersion, Workout
from trainsync.modules.training.program_snapshot import ProgramSnapshot
from trainsync.modules.training.progression import Rules
from trainsync.modules.training.repository import ExerciseRepository, ProgramRepository
from trainsync.modules.training.repository.programs import ChangedProgram
from trainsync.modules.training.workout_detail import planned_exercises

PROGRAMS = "/v1/training/programs"
NEXT_DAY = f"{PROGRAMS}/active/next-day"
WORKOUTS = "/v1/training/workouts"
SQUAT, BENCH, CURL = "back-squat", "bench-press", "dumbbell-curl"

CREATED = datetime(2026, 11, 29, 9, 0, tzinfo=UTC)
SESSIONS = (datetime(2026, 12, 7, 18, 0, tzinfo=UTC), datetime(2026, 12, 10, 18, 0, tzinfo=UTC))
APPROVED = datetime(2026, 12, 13, 20, 37, 5, tzinfo=UTC)
AFTER = datetime(2026, 12, 14, 18, 0, tzinfo=UTC)

# The action, the weight, the last weight, and whether a proposal set the weight.
Suggested = tuple[str, float | None, float | None, bool]


@pytest.fixture
async def app(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(integration_settings)
    app.state.clock = lambda: APPROVED
    async with LifespanManager(app):
        yield app


@pytest.fixture
async def alice(sessionmaker: async_sessionmaker[AsyncSession]) -> Account:
    return await create_user(sessionmaker, "alice@example.com")


@pytest.fixture
async def bob(sessionmaker: async_sessionmaker[AsyncSession]) -> Account:
    return await create_user(sessionmaker, "bob@example.com")


@pytest.fixture
async def ids(sessionmaker: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """The built-in exercises' ids by slug: every user sees them."""
    async with sessionmaker() as session:
        repo = ExerciseRepository(session, OWNER_ID)
        found = [await repo.by_slug(slug) for slug in (SQUAT, BENCH, CURL)]
    return {e.slug: e.id for e in found if e is not None}


async def _ok(response: httpx.Response, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


def _planned(exercise_id: int, kg: float | None, **dose: Any) -> dict[str, Any]:
    planned = {"sets": 3, "rep_min": 5, "rep_max": 8, "rest_seconds": 180, "progression": "double"}
    return {"exercise_id": exercise_id, "start_weight_kg": kg, **planned, **dose}


def _body(*days: list[dict[str, Any]]) -> dict[str, Any]:
    named = [{"name": f"Day {i}", "exercises": day} for i, day in enumerate(days)]
    return {"name": "Strength", "goal": "strength", "weeks": 8, "days": named}


@dataclass(frozen=True)
class Training:
    """A user's program and the API as that user."""

    api: httpx.AsyncClient
    user: Account
    program: int
    days: list[int]


async def _program(
    api: httpx.AsyncClient, user: Account, body: dict[str, Any], *, active: bool = True
) -> Training:
    made = await _ok(await api.post(PROGRAMS, json=body), 201)
    if active:
        await _ok(await api.post(f"{PROGRAMS}/{made['id']}/activate"))
    return Training(api, user, made["id"], [day["id"] for day in made["days"]])


async def _start(api: httpx.AsyncClient, at: datetime, day_id: int | None) -> dict[str, Any]:
    body = {"program_day_id": day_id, "started_at": at.isoformat()}
    return await _ok(await api.put(f"{WORKOUTS}/{uuid.uuid4()}", json=body), 201)


async def _log(
    api: httpx.AsyncClient,
    workout_id: int,
    at: datetime,
    exercise_id: int,
    kg: float,
    *reps: int,
    warmup: bool = False,
) -> None:
    for index, count in enumerate(reps):
        logged = {
            "exercise_id": exercise_id,
            "set_index": index,
            "reps": count,
            "weight_kg": kg,
            "is_warmup": warmup,
            "completed_at": at.isoformat(),
        }
        await _ok(await api.put(f"{WORKOUTS}/{workout_id}/sets/{uuid.uuid4()}", json=logged), 201)


async def _finish(api: httpx.AsyncClient, workout_id: int, at: datetime) -> dict[str, Any]:
    ended = {"ended_at": (at + timedelta(hours=1)).isoformat()}
    return await _ok(await api.post(f"{WORKOUTS}/{workout_id}/finish", json=ended))


async def _session(
    api: httpx.AsyncClient,
    at: datetime,
    day_id: int | None,
    exercise_id: int,
    kg: float,
    *reps: int,
    warmup: bool = False,
) -> None:
    """A finished workout with sets of one exercise."""
    workout = await _start(api, at, day_id)
    await _log(api, workout["id"], at, exercise_id, kg, *reps, warmup=warmup)
    await _finish(api, workout["id"], at)


async def _dated(
    sessionmaker: async_sessionmaker[AsyncSession], program_id: int, *times: datetime
) -> None:
    """Versions 1, 2, … of the program written at these times."""
    async with sessionmaker.begin() as session:
        for number, at in enumerate(times, start=1):
            await session.execute(
                update(ProgramVersion)
                .where(ProgramVersion.program_id == program_id, ProgramVersion.version == number)
                .values(created_at=at)
            )


async def _change(
    sessionmaker: async_sessionmaker[AsyncSession],
    of: Training,
    body: dict[str, Any],
    source: ChangeSource,
) -> None:
    """The program's next version with this content, written by this source."""
    days = [{"weekday": None, "start_time": None, **day} for day in body["days"]]
    content = ProgramSnapshot.model_validate({"format": 1, **body, "days": days})
    async with sessionmaker.begin() as session:
        programs = ProgramRepository(session, of.user.id)
        written = await programs.change(of.program, content, source=source)
    assert written is not None
    assert written.created


def _suggested(planned: list[dict[str, Any]]) -> list[Suggested]:
    found = [p["suggestion"] for p in planned]
    return [
        (s["action"], s["weight_kg"], s["previous_weight_kg"], s["from_proposal"]) for s in found
    ]


async def _plan(
    sessionmaker: async_sessionmaker[AsyncSession], of: Training, day_id: int
) -> list[Suggested]:
    """The suggestions of any day of the program, as the routine push reads them."""
    async with sessionmaker() as session:
        day = Workout(program_day_id=day_id)
        planned = await planned_exercises(session, of.user.id, day, Rules())
    return _suggested([p.model_dump(mode="json") for p in planned])


# ---------------------------------------------------------------- the weight, once


def _deload(squat: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Squat from a start weight of 60 kg to 90 and from 3 sets to 2, after 100 kg at RPE 9."""
    place = {"day_index": 0, "position": 0, "exercise_id": squat}
    changes = [
        {"type": "sets_changed", **place, "before": 3, "after": 2},
        {"type": "weight_changed", **place, "before": 60, "after": 90},
    ]
    reason = {
        "rule": "deload",
        "atomic": False,
        "exercise_id": squat,
        "trigger": "rpe",
        "rep_min": 5,
        "reps": [[7, 7, 6], [6, 6, 6]],
        "average_rpe": 9.5,
        "e1rm_kg": [123.33, 120.0],
        "from_kg": 100,
        "to_kg": 90,
    }
    return [{"change": c, "reason": 0, "minor": False} for c in changes], [reason]


async def test_an_approved_deload_is_the_next_suggestion_once(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    """Two sessions inside the rep range at 100 kg: by itself the progression holds 100. The
    approval makes it 90 in the next-day answer and in every answer of the session that uses it,
    its own sets logged or not; after that session the progression goes on from it: 8 and 8 of
    the 2 planned sets at 90 kg add 5 kg."""
    squat = ids[SQUAT]
    body = _body([_planned(squat, 60)])
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        trained = [await _program(mine, alice, body), await _program(theirs, bob, body)]
        for of in trained:
            await _session(of.api, SESSIONS[0], of.days[0], squat, 100, 7, 7, 6)
            await _session(of.api, SESSIONS[1], of.days[0], squat, 100, 6, 6, 6)
        hers = trained[0]
        before = await _ok(await theirs.get(NEXT_DAY))
        assert _suggested(before["planned"]) == [("hold", 100, 100, False)]
        proposal = await add_proposal(sessionmaker, alice.id, hers.program, *_deload(squat))
        await _ok(await mine.post(f"/v1/proposals/{proposal}/approve", json={}))
        await _dated(sessionmaker, hers.program, CREATED, APPROVED)

        (planned,) = (await _ok(await mine.get(NEXT_DAY)))["planned"]
        assert _suggested([planned]) == [("deload", 90, 100, True)]
        assert (planned["sets"], planned["start_weight_kg"]) == (2, 90)

        started = await _start(mine, AFTER, hers.days[0])
        answers = [started["planned"]]
        await _log(mine, started["id"], AFTER, squat, 90, 8, 8)
        answers.append((await _ok(await mine.get(f"{WORKOUTS}/{started['id']}")))["planned"])
        answers.append((await _ok(await mine.get(NEXT_DAY)))["planned"])  # it is still open
        answers.append((await _finish(mine, started["id"], AFTER))["planned"])
        answers.append((await _ok(await mine.get(f"{WORKOUTS}/{started['id']}")))["planned"])
        assert [_suggested(a) for a in answers] == [[("deload", 90, 100, True)]] * 5

        after = await _ok(await mine.get(NEXT_DAY))
        assert _suggested(after["planned"]) == [("increase", 95, 90, False)]
        assert await _ok(await theirs.get(NEXT_DAY)) == before


# ---------------------------------------------------------------- which session ends it (A20)

A_LIVE, B_LIVE = ("deload", 90, 95, True), ("deload", 85, 95, True)
ENDED = ("hold", 95, 95, False)


@pytest.mark.parametrize(
    ("on", "expected"),
    [
        pytest.param("day A", (ENDED, B_LIVE), id="the day itself"),
        pytest.param("day B", (A_LIVE, ENDED), id="another day that plans the exercise"),
        pytest.param("arms", (ENDED, ENDED), id="another day that does not"),
        pytest.param("no day", (ENDED, ENDED), id="no program day"),
        pytest.param("old program", (ENDED, ENDED), id="a day of another program"),
    ],
)
async def test_the_first_session_after_the_version_ends_it(
    on: str,
    expected: tuple[Suggested, Suggested],
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    """Squat on days A and B, an engine's weight on both (90 and 85); then Alice squats 95 kg on
    one of five kinds of day. Bob has the same version and no such session."""
    squat = ids[SQUAT]
    arms = [_planned(ids[CURL], 12)]
    body = _body([_planned(squat, 60)], [_planned(squat, 60)], arms)
    lighter = _body([_planned(squat, 90)], [_planned(squat, 85)], arms)
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        trained = [await _program(mine, alice, body), await _program(theirs, bob, body)]
        old = await _program(mine, alice, _body([_planned(squat, 40)]), active=False)
        for of in trained:
            for at, day in zip(SESSIONS, of.days[:2], strict=True):
                await _session(of.api, at, day, squat, 100, 7, 7, 6)
            await _change(sessionmaker, of, lighter, ChangeSource.ENGINE)
            await _dated(sessionmaker, of.program, CREATED, APPROVED)
        hers, his = trained
        day_a, day_b, arms_day = hers.days
        day_of = {"day A": day_a, "day B": day_b, "arms": arms_day, "old program": old.days[0]}
        await _session(mine, AFTER, day_of.get(on), squat, 95, 6, 6, 6)

    for day, suggestion in zip((day_a, day_b), expected, strict=True):
        assert await _plan(sessionmaker, hers, day) == [suggestion]
    assert await _plan(sessionmaker, his, his.days[0]) == [("deload", 90, 100, True)]
    assert await _plan(sessionmaker, his, his.days[1]) == [("deload", 85, 100, True)]


@pytest.mark.parametrize(
    ("at", "warmup", "last"),
    [
        pytest.param(AFTER, True, 100, id="warm-ups alone"),
        pytest.param(APPROVED - timedelta(hours=2), False, 95, id="started before the version"),
    ],
)
async def test_a_session_that_does_not_use_it(
    at: datetime,
    warmup: bool,
    last: float,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    squat = ids[SQUAT]
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        trained = [
            await _program(api, user, _body([_planned(squat, 60)]))
            for api, user in ((mine, alice), (theirs, bob))
        ]
        for of in trained:
            await _session(of.api, SESSIONS[0], of.days[0], squat, 100, 7, 7, 6)
            await _change(sessionmaker, of, _body([_planned(squat, 90)]), ChangeSource.ENGINE)
            await _dated(sessionmaker, of.program, CREATED, APPROVED)
        hers, his = trained
        await _session(mine, at, hers.days[0], squat, 95, 6, 6, 6, warmup=warmup)

    assert await _plan(sessionmaker, hers, hers.days[0]) == [("deload", 90, last, True)]
    assert await _plan(sessionmaker, his, his.days[0]) == [("deload", 90, 100, True)]


async def test_a_session_ends_only_what_it_trained(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    """Day A plans squat and bench, day B squat. Squat was only ever trained on day B. One engine
    version sets day A's squat to 90, the next its bench to 65; then Alice benches alone. Her
    squat on day A still waits, for a session the program has never had."""
    squat, bench = ids[SQUAT], ids[BENCH]

    def days(squat_kg: float, bench_kg: float) -> dict[str, Any]:
        return _body([_planned(squat, squat_kg), _planned(bench, bench_kg)], [_planned(squat, 60)])

    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        trained = [
            await _program(mine, alice, days(60, 50)),
            await _program(theirs, bob, days(60, 50)),
        ]
        for of in trained:
            await _session(of.api, SESSIONS[0], of.days[0], bench, 70, 7, 7, 6)
            await _session(of.api, SESSIONS[1], of.days[1], squat, 100, 7, 7, 6)
            await _change(sessionmaker, of, days(90, 50), ChangeSource.ENGINE)
            await _change(sessionmaker, of, days(90, 65), ChangeSource.ENGINE)
            later = APPROVED + timedelta(hours=1)
            await _dated(sessionmaker, of.program, CREATED, APPROVED, later)
        hers, his = trained
        await _session(mine, AFTER, hers.days[0], bench, 65, 7, 7, 6)

    waits = ("deload", 90, 100, True)
    assert await _plan(sessionmaker, hers, hers.days[0]) == [waits, ("hold", 65, 65, False)]
    assert await _plan(sessionmaker, his, his.days[0]) == [waits, ("deload", 65, 70, True)]
    assert await _plan(sessionmaker, hers, hers.days[1]) == [("hold", 100, 100, False)]


# ---------------------------------------------------------------- which version sets it


async def test_a_user_s_edit_keeps_its_meaning_and_ends_an_engine_s_weight(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    """Alice's own start weight changes no suggestion of an exercise with history, before the
    engine's version or after it; another dose there keeps the engine's weight. Bob, with the
    engine's version alone, keeps it throughout."""
    squat = ids[SQUAT]
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        hers = await _program(mine, alice, _body([_planned(squat, 60)]))
        his = await _program(theirs, bob, _body([_planned(squat, 60)]))
        for of in (hers, his):
            await _session(of.api, SESSIONS[0], of.days[0], squat, 100, 7, 7, 6)
        edits = [
            (ChangeSource.USER, _planned(squat, 80), ("hold", 100, 100, False)),
            (ChangeSource.ENGINE, _planned(squat, 90), ("deload", 90, 100, True)),
            (ChangeSource.USER, _planned(squat, 90, rep_min=6, sets=2), ("deload", 90, 100, True)),
            (ChangeSource.USER, _planned(squat, 85, rep_min=6, sets=2), ("hold", 100, 100, False)),
            # The weight last lifted, as a stall with more reps can propose it.
            (
                ChangeSource.ENGINE,
                _planned(squat, 100, rep_min=6, sets=2),
                ("hold", 100, 100, True),
            ),
        ]
        await _change(sessionmaker, his, _body([_planned(squat, 90)]), ChangeSource.ENGINE)
        await _dated(sessionmaker, his.program, CREATED, APPROVED)
        times = [CREATED]
        for number, (source, planned, expected) in enumerate(edits):
            if source is ChangeSource.USER:
                await _ok(await mine.put(f"{PROGRAMS}/{hers.program}", json=_body([planned])))
            else:
                await _change(sessionmaker, hers, _body([planned]), source)
            times.append(APPROVED + timedelta(minutes=number))
            await _dated(sessionmaker, hers.program, *times)
            assert await _plan(sessionmaker, hers, hers.days[0]) == [expected], number
            assert await _plan(sessionmaker, his, his.days[0]) == [("deload", 90, 100, True)]


async def test_an_exercise_an_engine_put_in_goes_on_from_its_own_history(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    """A1: the engine swaps bench for curl and adds a bench at the end of day 2, both with a start
    weight of their own; both were lifted before at another weight, which stands."""
    squat, bench, curl = ids[SQUAT], ids[BENCH], ids[CURL]
    body = _body([_planned(squat, 60), _planned(bench, 50)], [_planned(squat, 60)])
    changed = _body(
        [_planned(squat, 60), _planned(curl, 20)], [_planned(squat, 60), _planned(bench, 55)]
    )
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        trained = [await _program(mine, alice, body), await _program(theirs, bob, body)]
        for of in trained:
            await _session(of.api, SESSIONS[0], None, curl, 12, 7, 7, 6)
            await _session(of.api, SESSIONS[1], None, bench, 70, 7, 7, 6)
        hers, his = trained
        await _change(sessionmaker, hers, changed, ChangeSource.ENGINE)
        await _dated(sessionmaker, hers.program, CREATED, APPROVED)

    start = ("start", 60, None, False)
    assert await _plan(sessionmaker, hers, hers.days[0]) == [start, ("hold", 12, 12, False)]
    assert await _plan(sessionmaker, hers, hers.days[1]) == [start, ("hold", 70, 70, False)]
    assert await _plan(sessionmaker, his, his.days[0]) == [start, ("hold", 70, 70, False)]


# ---------------------------------------------------------------- what it reads


@contextmanager
def _statements(engine: AsyncEngine) -> Iterator[list[str]]:
    seen: list[str] = []

    def note(_c: Any, _cur: Any, statement: str, *_rest: Any) -> None:
        seen.append(" ".join(statement.split()))

    event.listen(engine.sync_engine, "before_cursor_execute", note)
    try:
        yield seen
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", note)


async def test_a_weight_of_a_proposal_is_one_without_a_history_too(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    """The sessions a proposal answered can be deleted after it: what is left is a start weight the
    engine set, and no session has used it. Bob's is his own."""
    squat = ids[SQUAT]
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        hers = await _program(mine, alice, _body([_planned(squat, 60)]))
        his = await _program(theirs, bob, _body([_planned(squat, 60)]))
        await _change(sessionmaker, hers, _body([_planned(squat, 90)]), ChangeSource.ENGINE)
        await _change(sessionmaker, his, _body([_planned(squat, 90)]), ChangeSource.USER)
    assert await _plan(sessionmaker, hers, hers.days[0]) == [("start", 90, None, True)]
    assert await _plan(sessionmaker, his, his.days[0]) == [("start", 90, None, False)]


async def test_a_program_without_engine_versions_costs_one_more_query(
    app: FastAPI,
    engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    """The day's plan, its exercises, their last sets and that session were read before; the one
    more asks for an engine's version. Alice's program has two versions of her own; Bob's has an
    engine's, and it costs her nothing. He has no history, so the first three are his too, and
    beside that question he is asked for his last sessions and for the versions."""
    squat = ids[SQUAT]
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        hers = await _program(mine, alice, _body([_planned(squat, 60)]))
        his = await _program(theirs, bob, _body([_planned(squat, 60)]))
        await _session(mine, SESSIONS[0], hers.days[0], squat, 100, 7, 7, 6)
        await _ok(await mine.put(f"{PROGRAMS}/{hers.program}", json=_body([_planned(squat, 70)])))
        await _change(sessionmaker, his, _body([_planned(squat, 90)]), ChangeSource.ENGINE)

    with _statements(engine) as seen:
        assert await _plan(sessionmaker, hers, hers.days[0]) == [("hold", 100, 100, False)]
    assert len(seen) == 5, seen
    assert len([s for s in seen if "program_versions" in s]) == 1
    assert not any("snapshot" in s for s in seen)
    with _statements(engine) as seen:
        assert await _plan(sessionmaker, his, his.days[0]) == [("start", 90, None, True)]
    assert len(seen) == 6, seen


async def test_the_versions_since_a_time(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    """A21: the version in force at that time and every later one, oldest first; another user's
    program has none."""
    times = [CREATED + timedelta(weeks=n) for n in range(4)]
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        hers = await _program(mine, alice, _body([_planned(ids[SQUAT], 60)]))
        his = await _program(theirs, bob, _body([_planned(ids[SQUAT], 60)]))
    for of in (hers, his):
        for kg in (70, 80, 90):
            body = _body([_planned(ids[SQUAT], kg)])
            await _change(sessionmaker, of, body, ChangeSource.ENGINE)
        await _dated(sessionmaker, of.program, *times)

    async def since(of: Training, reader: Account, at: datetime) -> list[tuple[int, int]]:
        async with sessionmaker() as session:
            found = await ProgramRepository(session, reader.id).versions_since(of.program, at)
        return [(v.user_id, v.version) for v in found]

    day = timedelta(days=1)
    everything = [(alice.id, n) for n in (1, 2, 3, 4)]
    assert await since(hers, alice, times[0] - day) == everything  # none in force yet
    assert await since(hers, alice, times[0] + day) == everything
    assert await since(hers, alice, times[2] - day) == everything[1:]
    assert await since(hers, alice, times[2]) == everything[1:]
    assert await since(hers, alice, times[2] + day) == everything[2:]
    assert await since(hers, alice, times[3] + day) == everything[3:]
    assert await since(hers, bob, times[0] - day) == []


async def test_the_program_an_engine_changed_is_the_user_s(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    """The read every suggestion starts with: the day's program and its first engine version, for
    the user whose day it is and nobody else."""
    body = _body([_planned(ids[CURL], 12)], [_planned(ids[SQUAT], 60)])
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        hers, his = await _program(mine, alice, body), await _program(theirs, bob, body)
    for kg in (70, 80):
        lighter = _body([_planned(ids[CURL], 12)], [_planned(ids[SQUAT], kg)])
        await _change(sessionmaker, hers, lighter, ChangeSource.ENGINE)
    await _dated(sessionmaker, hers.program, CREATED, APPROVED, AFTER)

    async def changed(reader: Account, day_id: int) -> ChangedProgram | None:
        async with sessionmaker() as session:
            return await ProgramRepository(session, reader.id).changed_by(day_id, PROPOSING)

    assert await changed(alice, hers.days[1]) == ChangedProgram(hers.program, 1, APPROVED)
    assert await changed(bob, hers.days[1]) is None
    assert await changed(bob, his.days[1]) is None
