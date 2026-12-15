"""The routine push against fake_hevy (P9.17, plan parts 3 and 4; ADR 0040, "Routine push").

alice is on fake account 1 and bob on fake account 2; the job's clock is the fake's, so a marker
and the `created_at` Hevy's list gives compare on one clock. A "kill" is a `BaseException` raised
by the write right after a call, which no `except Exception` catches: the worker stopped between
Hevy's answer and the commit of its result (R1)."""

import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from arq import Retry
from fastapi import FastAPI
from prometheus_client import REGISTRY
from pydantic import SecretStr
from sqlalchemy import event, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from fake_hevy.seed import FakeExercise, FakeSet, FakeWorkout, template
from fake_hevy.state import FakeHevyState, UnknownReferenceError
from fake_strava.clock import FakeClock
from tests.support.accounts import Account, signed_in
from tests.support.hevy import NOW
from tests.support.hevy_connections import KEY_1, KEY_2, connect_hevy, queued
from tests.support.hevy_links import NoQueue, job_ctx, link_template, links_of
from tests.support.hevy_routines import (
    PROGRAM,
    PROGRAMS,
    active_program,
    connect_pushing,
    exercise_ids,
    fake_requests,
    ours,
    program_body,
    program_of,
    requests_between,
    routine_rows,
    routines_made,
    switch_push,
)
from tests.support.hevy_workouts import hevy_workout_json, store_hevy_workout
from trainsync.core.crypto import TokenCipher
from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.errors import HevyCircuitOpen, HevyRateLimited, HevyUnavailable
from trainsync.integrations.hevy.models import Workout
from trainsync.modules.hevy import routine_push
from trainsync.modules.hevy.access import HevyAccess
from trainsync.modules.hevy.apply import AppliedEvent, apply_updated
from trainsync.modules.hevy.link_repository import HevyExerciseLinkRepository
from trainsync.modules.hevy.models import HevyConnection, HevyStatus, LinkOrigin
from trainsync.modules.hevy.routine_repository import HevyRoutineRepository
from trainsync.modules.hevy.tasks import (
    HEVY_CTX_KEY,
    hevy_backfill,
    hevy_push_routines,
    hevy_reproject,
    hevy_sync,
    schedule_hevy_routines,
)
from trainsync.modules.hevy.webhook import handle_webhook_event
from trainsync.modules.training.models import ChangeSource, Exercise, ProgramDay, ProgramVersion
from trainsync.modules.training.program_snapshot import ProgramSnapshot, snapshot_of
from trainsync.modules.training.repository import ProgramRepository

BENCH = "79D0BB3A"
SQUAT = "D04AC939"
LANDMINE = "Zercher Press"  # a custom exercise of alice's; fake_hevy seeds no such template
W1 = "0d3c2b1a-0000-4000-8000-0000000000f1"  # a Hevy workout


class _Killed(BaseException):
    """The worker stopped between Hevy's answer and the write of its result."""


Run = Callable[[], Awaitable[str]]


@pytest.fixture
def push(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_clock: FakeClock,
) -> Callable[[int], Run]:
    """The push job of a user, as the worker runs it, on the fake's clock."""

    def of(user_id: int) -> Run:
        ctx = job_ctx(
            sessionmaker, cipher, hevy_client, f"hevy-push:{user_id}", clock=fake_clock.now
        )
        return lambda: hevy_push_routines(ctx, user_id)

    return of


async def test_the_first_push_makes_one_folder_and_one_routine_per_day(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    fake_clock: FakeClock,
    push: Callable[[int], Run],
    alice: Account,
    bob: Account,
) -> None:
    """Acceptance row 2: one folder titled with the program's name, a routine per day titled by
    the day with the note, each set with its rep range and the suggested weight (the start weight:
    no history yet); the rows hold Hevy's ids. bob's account gets none of it."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    await connect_pushing(sessionmaker, cipher, bob, KEY_2)
    days = [("Upper A", ["bench-press"]), ("Lower A", ["back-squat"]), ("Upper B", ["bench-press"])]
    async with signed_in(app, alice) as api:
        day_ids = await active_program(api, sessionmaker, days)
    bob_before = len(fake_hevy.account_number(2).routines), len(fake_hevy.account_number(2).folders)

    assert await push(alice.id)() == "pushed"

    folders, routines = ours(fake_hevy.account_number(1))
    assert len(folders) == 1
    by_title = {r.title: r for r in routines}
    assert list(by_title) == ["Upper A", "Lower A", "Upper B"]
    upper = by_title["Upper A"]
    assert upper.notes is not None
    assert upper.notes.startswith("Managed by trainsync")
    ((exercise,),) = [upper.exercises]
    assert (exercise["exercise_template_id"], exercise["rest_seconds"]) == (BENCH, 90)
    assert [(s["type"], s["weight_kg"], s["reps"], s["rep_range"]) for s in exercise["sets"]] == [
        ("normal", 60.0, None, {"start": 8, "end": 12})
    ] * 3
    assert by_title["Lower A"].exercises[0]["exercise_template_id"] == SQUAT
    rows = await routine_rows(sessionmaker, alice.id)
    assert [r.program_day_id for r in rows] == day_ids
    assert [r.hevy_routine_id for r in rows] == [by_title[d].id for d, _ in days]
    assert {r.hevy_folder_id for r in rows} == {folders[0]}
    assert all(r.payload_hash is not None and len(r.payload_hash) == 32 for r in rows)
    assert {(r.program_version, r.create_sent_at, r.last_error) for r in rows} == {(1, None, None)}
    assert await routines_made(sessionmaker, alice.id) == 3
    after = len(fake_hevy.account_number(2).routines), len(fake_hevy.account_number(2).folders)
    assert after == bob_before
    assert await routine_rows(sessionmaker, bob.id) == []


async def test_a_second_push_with_nothing_changed_makes_no_hevy_call(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy_client: httpx.AsyncClient,
    push: Callable[[int], Run],
    alice: Account,
) -> None:
    """Acceptance row 2: the second run reads no list and writes nothing at Hevy."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        await active_program(
            api, sessionmaker, [("Upper A", ["bench-press"]), ("Lower A", [LANDMINE])]
        )
    assert await push(alice.id)() == "pushed"
    before = await fake_requests(fake_hevy_client)

    with capture_logs() as logs:
        assert await push(alice.id)() == "unchanged"

    assert await fake_requests(fake_hevy_client) == before
    (line,) = [e for e in logs if e["event"] == "hevy_routines_pushed"]
    assert (line["created"], line["updated"], line["unchanged"]) == (0, 0, 2)


async def test_an_approved_weight_is_sent_until_a_session_has_used_it(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    push: Callable[[int], Run],
    alice: Account,
    bob: Account,
) -> None:
    """P9.5, ADR 0045: the routine's weight is the next-day suggestion's. Both users benched 80 kg
    once; an engine's version takes alice's bench to 70, and her session at 70 ends it: 12 reps
    in every set make the next one 72.5. bob's routine stays at 80."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    await connect_pushing(sessionmaker, cipher, bob, KEY_2)
    bench = (await exercise_ids(sessionmaker))["bench-press"]

    def sent(number: int) -> set[float | None]:
        (routine,) = ours(fake_hevy.account_number(number))[1]
        return {s["weight_kg"] for s in routine.exercises[0]["sets"]}

    async def train(api: httpx.AsyncClient, at: datetime, kg: float, reps: int) -> None:
        workout = f"/v1/training/workouts/{uuid.uuid4()}"
        started = await api.put(workout, json={"started_at": at.isoformat()})
        assert started.status_code == 201, started.text
        for index in range(3):
            logged = {"exercise_id": bench, "set_index": index, "reps": reps, "weight_kg": kg}
            answer = await api.put(
                f"/v1/training/workouts/{started.json()['id']}/sets/{uuid.uuid4()}",
                json={**logged, "completed_at": at.isoformat()},
            )
            assert answer.status_code == 201, answer.text

    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        for api, user in ((mine, alice), (theirs, bob)):
            day_ids = await active_program(api, sessionmaker, [("Upper A", ["bench-press"])])
            await train(api, NOW - timedelta(days=3), 80, 10)
            assert await push(user.id)() == "pushed"
            if user == alice:
                program_id = await program_of(sessionmaker, day_ids[0])
        assert (sent(1), sent(2)) == ({80.0}, {80.0})

        async with sessionmaker.begin() as session:
            programs = ProgramRepository(session, alice.id)
            tree = await programs.tree(program_id)
            assert tree is not None
            content = snapshot_of(tree.program, tree.days).model_dump()
            content["days"][0]["exercises"][0]["start_weight_kg"] = 70
            lighter = ProgramSnapshot.model_validate(content)
            await programs.change(program_id, lighter, source=ChangeSource.ENGINE)
            await session.execute(
                update(ProgramVersion)
                .where(ProgramVersion.program_id == program_id, ProgramVersion.version == 2)
                .values(created_at=NOW)
            )
        assert (await push(alice.id)(), await push(bob.id)()) == ("pushed", "unchanged")
        assert (sent(1), sent(2)) == ({70.0}, {80.0})

        await train(mine, NOW + timedelta(days=1), 70, 12)
        assert (await push(alice.id)(), await push(bob.id)()) == ("pushed", "unchanged")
        assert (sent(1), sent(2)) == ({72.5}, {80.0})


@pytest.mark.parametrize("when", ["before the run", "after the folder"])
async def test_with_push_off_nothing_is_ever_sent(
    when: str,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    fake_clock: FakeClock,
    push: Callable[[int], Run],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
) -> None:
    """Acceptance row 4b: with the switch off, alice activates a program, edits it, reverts it,
    finishes a workout of it and gets a Hevy workout applied, the daily cron runs, and the job
    runs after each: no request for her key and no row; switched on, the next run makes them.
    The switch is read again before each write: switched off after the folder, no routine is
    sent."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1, push=when == "after the folder")
    before = await fake_requests(fake_hevy_client)
    async with signed_in(app, alice) as api:
        day_ids = await active_program(api, sessionmaker, [("Upper A", ["bench-press"])])
        if when == "after the folder":
            store_folder = routine_push._store_folder

            async def then_off(*args: Any) -> None:
                await store_folder(*args)  # committed: the switch goes off after it
                await switch_push(sessionmaker, alice.id, False)

            monkeypatch.setattr(routine_push, "_store_folder", then_off)
            assert await push(alice.id)() == "off"
            requests = requests_between(before, await fake_requests(fake_hevy_client))
            assert requests == {"POST /v1/routine_folders": {"201": 1}}
            assert [r.hevy_routine_id for r in await routine_rows(sessionmaker, alice.id)] == [None]
            return
        assert await push(alice.id)() == "off"
        program_id = await program_of(sessionmaker, day_ids[0])
        ids = await exercise_ids(sessionmaker)
        both = program_body(ids, [("Upper A", ["bench-press", "back-squat"])])
        assert (await api.put(f"{PROGRAMS}/{program_id}", json=both)).status_code == 200
        assert await push(alice.id)() == "off"
        reverted = await api.post(f"{PROGRAMS}/{program_id}/revert", json={"version": 1})
        assert reverted.status_code == 200, reverted.text
        assert await push(alice.id)() == "off"
        day = {"program_day_id": day_ids[0]}
        started = await api.put(f"/v1/training/workouts/{uuid.uuid4()}", json=day)
        assert started.status_code == 201, started.text
        finish = f"/v1/training/workouts/{started.json()['id']}/finish"
        assert (await api.post(finish, json={})).status_code == 200
        assert await push(alice.id)() == "off"
    await link_template(
        sessionmaker, alice.id, BENCH, origin=LinkOrigin.BUILTIN, exercise_id=ids["bench-press"]
    )
    workout = Workout.model_validate(hevy_workout_json(W1, sets=3))
    applied = await apply_updated(sessionmaker, alice.id, workout, NOW)
    assert applied.event is AppliedEvent.UPDATED
    assert await push(alice.id)() == "off"
    fake_clock.set(fake_clock.now().replace(hour=alice.id % 24))
    queue = _Recording()
    ctx = job_ctx(sessionmaker, cipher, None, "cron", clock=fake_clock.now, queue=queue)  # type: ignore[arg-type]
    assert await schedule_hevy_routines(ctx) == 0
    assert queue.pushes == []
    assert requests_between(before, await fake_requests(fake_hevy_client)) == {}
    assert await routine_rows(sessionmaker, alice.id) == []

    await switch_push(sessionmaker, alice.id, True)
    assert await push(alice.id)() == "pushed"
    assert [r.program_day_id for r in await routine_rows(sessionmaker, alice.id)] == day_ids
    assert len(ours(fake_hevy.account_number(1))[1]) == 1


class _Recording:
    def __init__(self) -> None:
        self.pushes: list[int] = []

    async def enqueue_hevy_push_routines(self, user_id: int) -> bool:
        self.pushes.append(user_id)
        return True


async def test_a_new_program_version_is_pushed_once(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    push: Callable[[int], Run],
    alice: Account,
    bob: Account,
) -> None:
    """Acceptance row 4a: alice's `PUT` that changes day 2 queues her push; the run sends one
    `PUT`, day 2's, and stores the new version on all three rows; the same body again writes no
    version and the next run sends nothing. bob's routines stay as they were."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    await connect_pushing(sessionmaker, cipher, bob, KEY_2)
    ids = await exercise_ids(sessionmaker)
    async with signed_in(app, bob) as api:
        await active_program(api, sessionmaker, [("Push", ["bench-press"])])
    assert await push(bob.id)() == "pushed"
    bobs = {r.id: (r.title, list(r.exercises)) for r in ours(fake_hevy.account_number(2))[1]}
    days = [("Upper A", ["bench-press"]), ("Lower A", ["back-squat"]), ("Upper B", ["bench-press"])]
    async with signed_in(app, alice) as api:
        day_ids = await active_program(api, sessionmaker, days)
        assert await push(alice.id)() == "pushed"
        program_id = await program_of(sessionmaker, day_ids[0])
        await _drop_queued(app)
        before = await fake_requests(fake_hevy_client)
        changed = [days[0], ("Lower A", ["back-squat", "bench-press"]), days[2]]
        for _ in range(2):  # the second writes no version
            edited = await api.put(f"{PROGRAMS}/{program_id}", json=program_body(ids, changed))
            assert edited.status_code == 200, edited.text
        assert edited.json()["version"] == 2
    assert [job for job in await queued(app) if job[0] == "hevy_push_routines"] == [
        ("hevy_push_routines", (alice.id,), f"hevy-push:{alice.id}")
    ]

    assert await push(alice.id)() == "pushed"

    assert requests_between(before, await fake_requests(fake_hevy_client)) == {
        "PUT /v1/routines/{routine_id}": {"200": 1}
    }
    rows = await routine_rows(sessionmaker, alice.id)
    assert [r.program_version for r in rows] == [2, 2, 2]
    lower = fake_hevy.account_number(1).routines[rows[1].hevy_routine_id or ""]
    assert [e["exercise_template_id"] for e in lower.exercises] == [SQUAT, BENCH]
    assert await push(alice.id)() == "unchanged"
    assert requests_between(before, await fake_requests(fake_hevy_client)) == {
        "PUT /v1/routines/{routine_id}": {"200": 1}
    }
    after = {r.id: (r.title, list(r.exercises)) for r in ours(fake_hevy.account_number(2))[1]}
    assert after == bobs


async def _drop_queued(app: FastAPI) -> None:
    """Every queued job dropped: what the steps before the one under test queued."""
    await app.state.job_queue.pool.flushdb()


class _Pushes(NoQueue):
    """Records the routine pushes and the summaries a Hevy job queues; any other job fails."""

    def __init__(self) -> None:
        self.pushes: list[int] = []
        self.summaries: list[int] = []

    async def enqueue_hevy_push_routines(self, user_id: int) -> bool:
        self.pushes.append(user_id)
        return True

    async def enqueue_hevy_summary(self, workout_id: int) -> bool:
        self.summaries.append(workout_id)
        return True


def _bench_workout(fake_clock: FakeClock, workout_id: str) -> FakeWorkout:
    """3 sets of the bench press, ended an hour ago, saved a minute later."""
    end = fake_clock.now() - timedelta(hours=1)
    sets = [FakeSet(i, "normal", 60, 8) for i in range(3)]
    return FakeWorkout(
        id=workout_id,
        title="Push",
        start_time=end - timedelta(hours=1),
        end_time=end,
        created_at=end + timedelta(minutes=1),
        updated_at=end + timedelta(minutes=1),
        exercises=[FakeExercise(0, template(BENCH), sets)],
    )


@pytest.mark.parametrize("case", ["sync", "webhook", "backfill", "reproject"])
async def test_the_hevy_jobs_queue_the_push_only_while_it_is_on(
    case: str,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    fake_clock: FakeClock,
    alice: Account,
    bob: Account,
) -> None:
    """Plan 4.1 (Q9): a Hevy run that wrote a workout queues the push by name, only while the
    user's push is on: the incremental sync, the webhook, the first import at its end, a
    re-projection that changed a workout. alice's push is on, bob's off; both runs write."""
    bench = (await exercise_ids(sessionmaker))["bench-press"]
    for user, number, on in ((alice, 1, True), (bob, 2, False)):
        key = KEY_1 if number == 1 else KEY_2
        await connect_pushing(sessionmaker, cipher, user, key, push=on)
        await link_template(
            sessionmaker, user.id, BENCH, origin=LinkOrigin.BUILTIN, exercise_id=bench
        )
        account = fake_hevy.account_number(number)
        account.workouts = {W1: _bench_workout(fake_clock, W1)}
        account.deleted.clear()
        queue = _Pushes()
        ctx = job_ctx(
            sessionmaker,
            cipher,
            hevy_client,
            f"{case}:{user.id}",
            queue=queue,
            clock=fake_clock.now,
        )
        with capture_logs() as logs:
            assert (
                await _run_writing(case, ctx, sessionmaker, user.id, fake_clock)
                == {
                    "sync": "synced",
                    "webhook": "applied",
                    "backfill": "finished",
                    "reproject": "reprojected",
                }[case]
            )
        lines = [e for e in logs if e["event"] == "hevy_push_queued"]
        if on:
            assert queue.pushes == [user.id]
            assert lines == [
                {
                    "event": "hevy_push_queued",
                    "log_level": "info",
                    "user_id": user.id,
                    "path": case,
                    "push_enqueued": True,
                }
            ]
        else:
            assert (queue.pushes, lines) == ([], [])


async def _run_writing(
    case: str,
    ctx: dict[str, Any],
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    fake_clock: FakeClock,
) -> str:
    """The job of `case`, set up so that it writes the fake account's workout W1."""
    if case == "backfill":
        return await hevy_backfill(ctx, user_id)
    if case == "webhook":
        payload = {"user_id": user_id, "workout_id": W1}
        outcome, _ = await handle_webhook_event(ctx[HEVY_CTX_KEY], payload, fake_clock.now())
        return outcome
    if case == "reproject":
        # Stored before the bench was linked: its sets were skipped, the link brings them.
        raw = hevy_workout_json(W1, sets=3)
        await store_hevy_workout(sessionmaker, user_id, raw, skipped={"no_link": 3})
        return await hevy_reproject(ctx, user_id, None)
    async with sessionmaker.begin() as session:
        started = fake_clock.now() - timedelta(hours=3)
        await session.execute(
            update(HevyConnection)
            .where(HevyConnection.user_id == user_id)
            .values(backfill_started_at=started, backfill_finished_at=started, events_since=started)
        )
    return await hevy_sync(ctx, user_id)


async def test_the_cron_queues_the_hour_s_users_with_push_on(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_clock: FakeClock,
    alice: Account,
    bob: Account,
) -> None:
    """The daily run: this hour's bucket (`user_id % 24`), push on and `active` only; nothing
    while Hevy is off; its line."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    await connect_pushing(sessionmaker, cipher, bob, KEY_2, push=False)
    for user in (alice, bob):
        fake_clock.set(fake_clock.now().replace(hour=user.id % 24))
        queue = _Recording()
        ctx = job_ctx(sessionmaker, cipher, None, "cron", clock=fake_clock.now, queue=queue)  # type: ignore[arg-type]
        with capture_logs() as logs:
            queued = await schedule_hevy_routines(ctx)
        assert queue.pushes == ([alice.id] if user is alice else [])
        assert queued == len(queue.pushes)
        (line,) = [e for e in logs if e["event"] == "hevy_routines_scheduled"]
        assert (line["hour"], line["users"]) == (user.id % 24, queued)
    fake_clock.set(fake_clock.now().replace(hour=alice.id % 24))
    off = job_ctx(
        sessionmaker,
        cipher,
        None,  # type: ignore[arg-type]
        "cron",
        clock=fake_clock.now,
        queue=_Recording(),  # type: ignore[arg-type]
        enabled=False,
    )
    assert await schedule_hevy_routines(off) == 0


async def test_21_updates_in_one_window_send_20_and_the_last_waits(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy_client: httpx.AsyncClient,
    fake_clock: FakeClock,
    push: Callable[[int], Run],
    alice: Account,
) -> None:
    """Acceptance row 6, injected clock: a 7-day program, then three edits of every day at one
    clock time: 20 updates reach the fake, the 21st waits 5 minutes and a second (`limited`), and
    the fake answers no 429; once both clocks moved by that much, the 21st goes."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    days = [(f"Day {n}", ["bench-press"]) for n in range(1, 8)]
    async with signed_in(app, alice) as api:
        day_ids = await active_program(api, sessionmaker, days)
    assert await push(alice.id)() == "pushed"
    before = await fake_requests(fake_hevy_client)

    async def edit() -> None:
        async with sessionmaker.begin() as session:
            await session.execute(
                text(
                    "UPDATE program_exercises SET rest_seconds = rest_seconds + 1 "
                    "WHERE program_day_id = ANY(:days)"
                ),
                {"days": day_ids},
            )

    for _ in range(2):
        await edit()
        assert await push(alice.id)() == "pushed"
    await edit()
    with capture_logs() as logs, pytest.raises(Retry) as limited:
        await push(alice.id)()
    assert limited.value.defer_score == 301_000
    (line,) = [e for e in logs if e["event"] == "hevy_routines_limited"]
    assert (line["log_level"], line["write"]) == ("info", "routine_update")
    assert requests_between(before, await fake_requests(fake_hevy_client)) == {
        "PUT /v1/routines/{routine_id}": {"200": 20}
    }

    fake_clock.advance(301)
    assert await push(alice.id)() == "pushed"
    assert requests_between(before, await fake_requests(fake_hevy_client)) == {
        "PUT /v1/routines/{routine_id}": {"200": 21}
    }


def _kill(monkeypatch: pytest.MonkeyPatch, owner: type, name: str) -> None:
    async def killed(*_: Any, **__: Any) -> None:
        raise _Killed

    monkeypatch.setattr(owner, name, killed)


@pytest.mark.parametrize(
    "case", ["folder-killed", "routine-killed", "template-killed", "routine-answer-lost"]
)
async def test_a_create_whose_result_was_not_stored_is_not_sent_again(
    case: str,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    push: Callable[[int], Run],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
    bob: Account,
) -> None:
    """R1: the run stops right after a create (killed before its result is written, or the answer
    lost after Hevy stored it); the next run settles it from Hevy's list, read once, and then two
    more runs back to back: one folder, one routine per day and one template at the fake, the
    rows hold the fake's ids, and each routine counts once. bob's account is untouched."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    await connect_pushing(sessionmaker, cipher, bob, KEY_2)
    async with signed_in(app, alice) as api:
        await active_program(
            api, sessionmaker, [("Upper A", ["bench-press", LANDMINE]), ("Lower A", ["back-squat"])]
        )
    if case == "folder-killed":
        _kill(monkeypatch, HevyRoutineRepository, "store_folder")
    elif case == "routine-killed":
        _kill(monkeypatch, HevyRoutineRepository, "store_created")
    elif case == "template-killed":
        _kill(monkeypatch, HevyExerciseLinkRepository, "write_pushed")
    else:
        write_pushed = HevyExerciseLinkRepository.write_pushed

        async def then_lose(self: HevyExerciseLinkRepository, *args: Any) -> None:
            await write_pushed(self, *args)
            fake_hevy.update_config({"lose_create_answers": 1})  # the next create: Upper A

        monkeypatch.setattr(HevyExerciseLinkRepository, "write_pushed", then_lose)
    stopped = (Retry,) if case == "routine-answer-lost" else (_Killed,)
    with pytest.raises(stopped):
        await push(alice.id)()
    monkeypatch.undo()
    before = await fake_requests(fake_hevy_client)

    assert await push(alice.id)() == "pushed"

    listed = {
        "folder-killed": "GET /v1/routine_folders",
        "routine-killed": "GET /v1/routines",
        "template-killed": "GET /v1/exercise_templates",
        "routine-answer-lost": "GET /v1/routines",
    }[case]
    requests = requests_between(before, await fake_requests(fake_hevy_client))
    assert requests[listed] == {"200": 1}
    # A routine taken from the list has no hash: trainsync's content is written into it at once.
    taken = {"routine-killed", "routine-answer-lost"}
    assert requests.get("PUT /v1/routines/{routine_id}") == ({"200": 1} if case in taken else None)
    for _ in range(2):
        assert await push(alice.id)() == "unchanged"
    account = fake_hevy.account_number(1)
    folders, routines = ours(account)
    assert len(folders) == 1
    assert sorted(r.title for r in routines) == ["Lower A", "Upper A"]
    assert [t.title for t in account.templates.values()].count(LANDMINE) == 1
    rows = await routine_rows(sessionmaker, alice.id)
    assert {r.hevy_routine_id for r in rows} == {r.id for r in routines}
    assert {r.hevy_folder_id for r in rows} == set(folders)
    assert await routines_made(sessionmaker, alice.id) == 2
    assert [t.title for t in fake_hevy.account_number(2).templates.values()].count(LANDMINE) == 0
    upper = next(r for r in routines if r.title == "Upper A")
    assert len(upper.exercises) == 2  # trainsync's content, also in a routine taken from the list


async def test_a_routine_deleted_in_hevy_is_made_again(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    push: Callable[[int], Run],
    alice: Account,
) -> None:
    """Q18: the update of a routine the user deleted in the app answers 404; the run makes it
    again and the row holds the new one; nothing counts as unmanaged."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        day_ids = await active_program(api, sessionmaker, [("Upper A", ["bench-press"])])
        assert await push(alice.id)() == "pushed"
        (row,) = await routine_rows(sessionmaker, alice.id)
        assert row.hevy_routine_id is not None
        del fake_hevy.account_number(1).routines[row.hevy_routine_id]
        async with sessionmaker.begin() as session:
            await session.execute(
                text("UPDATE program_exercises SET sets = 4 WHERE program_day_id = :day"),
                {"day": day_ids[0]},
            )

        assert await push(alice.id)() == "pushed"

        (again,) = await routine_rows(sessionmaker, alice.id)
        assert again.hevy_routine_id not in (None, row.hevy_routine_id)
        assert again.hevy_routine_id in fake_hevy.account_number(1).routines
        answer = (await api.get("/v1/me/hevy")).json()["routines"]
        assert (answer["managed"], answer["unmanaged"]) == (1, 0)


async def test_a_refused_payload_is_not_sent_again_until_it_changes(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy_client: httpx.AsyncClient,
    push: Callable[[int], Run],
    alice: Account,
) -> None:
    """Q19: alice linked the bench to a template the fake does not know: Hevy refuses the
    routine; the row keeps `hevy_refused:400` and the payload's hash, a warning names the status
    only; the same payload is not sent again, a changed one is."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    bench = (await exercise_ids(sessionmaker))["bench-press"]
    await link_template(
        sessionmaker, alice.id, "NOT-AT-HEVY", origin=LinkOrigin.MANUAL, exercise_id=bench
    )
    async with signed_in(app, alice) as api:
        day_ids = await active_program(api, sessionmaker, [("Upper A", ["bench-press"])])
    with capture_logs() as logs:
        assert await push(alice.id)() == "pushed"
    (row,) = await routine_rows(sessionmaker, alice.id)
    assert (row.hevy_routine_id, row.last_error, row.create_sent_at) == (
        None,
        "hevy_refused:400",
        None,
    )
    (warning,) = [e for e in logs if e["event"] == "hevy_routine_refused"]
    assert warning == {
        "event": "hevy_routine_refused",
        "log_level": "warning",
        "user_id": alice.id,
        "program_day_id": day_ids[0],
        "write": "routine_create",
        "status": 400,
    }
    before = await fake_requests(fake_hevy_client)
    assert await push(alice.id)() == "unchanged"
    assert await fake_requests(fake_hevy_client) == before

    async with sessionmaker.begin() as session:
        await session.execute(
            text("UPDATE program_exercises SET sets = 4 WHERE program_day_id = :day"),
            {"day": day_ids[0]},
        )
    assert await push(alice.id)() == "pushed"
    assert requests_between(before, await fake_requests(fake_hevy_client)) == {
        "POST /v1/routines": {"400": 1}
    }


async def test_an_exercise_without_a_template_gets_one_linked_as_pushed(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    push: Callable[[int], Run],
    alice: Account,
    bob: Account,
) -> None:
    """Spec item 4: alice's custom exercise gets one custom template at Hevy, by the reverse
    mapping, linked `pushed`; the routine holds it; a second run makes no template. bob's links
    and account are untouched."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    await connect_pushing(sessionmaker, cipher, bob, KEY_2)
    async with signed_in(app, alice) as api:
        await active_program(api, sessionmaker, [("Upper A", [LANDMINE])])
    assert await push(alice.id)() == "pushed"
    assert await push(alice.id)() == "unchanged"

    made = [t for t in fake_hevy.account_number(1).templates.values() if t.title == LANDMINE]
    assert [(t.type, t.primary_muscle_group, t.equipment, t.is_custom) for t in made] == [
        ("weight_reps", "shoulders", "barbell", True)
    ]
    links = await links_of(sessionmaker, alice.id)
    assert (links[made[0].id]["origin"], links[made[0].id]["hevy_title"]) == ("pushed", LANDMINE)
    (routine,) = ours(fake_hevy.account_number(1))[1]
    assert [e["exercise_template_id"] for e in routine.exercises] == [made[0].id]
    assert await links_of(sessionmaker, bob.id) == {}


async def test_a_template_hevy_refuses_leaves_its_exercise_out(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    push: Callable[[int], Run],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
) -> None:
    """Spec item 4: the fake refuses the template; the routine goes out without the exercise,
    `last_error` names it, and a warning holds its id and the status. A day with nothing to send
    makes no routine (Q16)."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)

    def refuse(*_: Any, **__: Any) -> str:
        raise UnknownReferenceError("exercise_type")

    monkeypatch.setattr(fake_hevy, "create_template", refuse)
    async with signed_in(app, alice) as api:
        await active_program(
            api, sessionmaker, [("Upper A", ["bench-press", LANDMINE]), ("Extra", [LANDMINE])]
        )
    async with sessionmaker() as session:
        custom = await session.scalar(
            select(Exercise.id).where(Exercise.user_id == alice.id, Exercise.name == LANDMINE)
        )
    with capture_logs() as logs:
        assert await push(alice.id)() == "pushed"

    upper, extra = await routine_rows(sessionmaker, alice.id)
    assert upper.last_error == f"template_failed:{custom}"
    assert (extra.hevy_routine_id, extra.last_error) == (None, "no_exercises")
    (routine,) = ours(fake_hevy.account_number(1))[1]
    assert [e["exercise_template_id"] for e in routine.exercises] == [BENCH]
    (warning,) = [e for e in logs if e["event"] == "hevy_template_refused"]
    assert (warning["log_level"], warning["exercise_id"], warning["status"]) == (
        "warning",
        custom,
        400,
    )


# A day whose custom exercise's template Hevy refuses (A34): alone it sends nothing
# (`no_exercises`), beside the bench it sends the rest (`template_failed:<id>`).
REFUSED_DAYS = {"sent nothing": [LANDMINE], "sent the rest": ["bench-press", LANDMINE]}


async def _refused_day(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
    day: str,
) -> int:
    """alice's one-day program, made while the fake refuses every template create; answers her
    custom exercise's id."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)

    def refuse(*_: Any, **__: Any) -> str:
        raise UnknownReferenceError("exercise_type")

    monkeypatch.setattr(fake_hevy, "create_template", refuse)
    async with signed_in(app, alice) as api:
        await active_program(api, sessionmaker, [("Upper A", REFUSED_DAYS[day])])
    async with sessionmaker() as session:
        custom = await session.scalar(
            select(Exercise.id).where(Exercise.user_id == alice.id, Exercise.name == LANDMINE)
        )
    assert custom is not None
    return int(custom)


@pytest.mark.parametrize("day", list(REFUSED_DAYS))
async def test_a_refused_template_is_not_sent_again_while_the_day_is_unchanged(
    day: str,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    push: Callable[[int], Run],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
) -> None:
    """A34 (acceptance row 2): the day keeps the hash of the draft that met the refused template
    create, with its `last_error`; the next run, as the daily cron's, reads no template list and
    sends no template and no routine: the fake's call log holds nothing new."""
    custom = await _refused_day(app, sessionmaker, cipher, fake_hevy, monkeypatch, alice, day)
    assert await push(alice.id)() == "pushed"
    (row,) = await routine_rows(sessionmaker, alice.id)
    error = "no_exercises" if day == "sent nothing" else f"template_failed:{custom}"
    assert row.last_error == error
    before = await fake_requests(fake_hevy_client)

    outcome = await push(alice.id)()

    assert requests_between(before, await fake_requests(fake_hevy_client)) == {}
    assert outcome == "unchanged"
    assert await routine_rows(sessionmaker, alice.id) == [row]


@pytest.mark.parametrize("day", list(REFUSED_DAYS))
async def test_a_changed_day_sends_its_refused_template_again(
    day: str,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    push: Callable[[int], Run],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
) -> None:
    """A34: alice renames the custom exercise whose template Hevy refused, so the day's draft
    changed: the next run sends that template create again. The fake takes it now, and the day's
    routine goes out with it, made for the day that sent nothing and written again for the day
    that sent the rest; the error is cleared."""
    custom = await _refused_day(app, sessionmaker, cipher, fake_hevy, monkeypatch, alice, day)
    assert await push(alice.id)() == "pushed"
    monkeypatch.undo()  # the fake takes template creates again
    async with signed_in(app, alice) as api:
        renamed = await api.patch(
            f"/v1/training/exercises/{custom}", json={"name": "Zercher Squat"}
        )
        assert renamed.status_code == 200, renamed.text
    before = await fake_requests(fake_hevy_client)

    outcome = await push(alice.id)()

    requests = requests_between(before, await fake_requests(fake_hevy_client))
    assert "GET /v1/exercise_templates" in requests
    routine_call = {
        "sent nothing": {"POST /v1/routines": {"201": 1}},
        "sent the rest": {"PUT /v1/routines/{routine_id}": {"200": 1}},
    }[day]
    assert {k: v for k, v in requests.items() if k != "GET /v1/exercise_templates"} == {
        "POST /v1/exercise_templates": {"200": 1},
        **routine_call,
    }
    assert outcome == "pushed"
    account = fake_hevy.account_number(1)
    (made,) = [t.id for t in account.templates.values() if t.title == "Zercher Squat"]
    (row,) = await routine_rows(sessionmaker, alice.id)
    assert row.last_error is None
    routine = account.routines[row.hevy_routine_id or ""]
    sent = [e["exercise_template_id"] for e in routine.exercises]
    assert sent == ([made] if day == "sent nothing" else [BENCH, made])


@pytest.mark.parametrize("day", list(REFUSED_DAYS))
async def test_a_changed_day_refused_again_is_not_sent_again(
    day: str,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    push: Callable[[int], Run],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
) -> None:
    """A34: after the rename the fake still refuses the template: the run sends the create again
    and the day keeps the hash of its changed draft, so the run after it makes no Hevy call."""
    custom = await _refused_day(app, sessionmaker, cipher, fake_hevy, monkeypatch, alice, day)
    assert await push(alice.id)() == "pushed"
    async with signed_in(app, alice) as api:
        renamed = await api.patch(
            f"/v1/training/exercises/{custom}", json={"name": "Zercher Squat"}
        )
        assert renamed.status_code == 200, renamed.text
    before = await fake_requests(fake_hevy_client)
    await push(alice.id)()
    after = await fake_requests(fake_hevy_client)
    assert requests_between(before, after)["POST /v1/exercise_templates"] == {"400": 1}

    outcome = await push(alice.id)()

    assert requests_between(after, await fake_requests(fake_hevy_client)) == {}
    assert outcome == "unchanged"
    (row,) = await routine_rows(sessionmaker, alice.id)
    error = "no_exercises" if day == "sent nothing" else f"template_failed:{custom}"
    assert row.last_error == error


async def test_another_program_activated_leaves_the_routines_unmanaged(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    push: Callable[[int], Run],
    alice: Account,
    bob: Account,
) -> None:
    """Spec item 7: the run removes the rows of the old program's days (their routines stay in
    Hevy) and makes a new folder and routines; `GET /v1/me/hevy` counts the old ones unmanaged.
    The removal is alice's alone: bob's pushed program keeps its rows and counts (A38)."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    await connect_pushing(sessionmaker, cipher, bob, KEY_2)
    async with signed_in(app, bob) as api:
        bob_days = await active_program(
            api, sessionmaker, [("Upper A", ["bench-press"]), ("Lower A", ["back-squat"])]
        )
        assert await push(bob.id)() == "pushed"
        bob_counts = (await api.get("/v1/me/hevy")).json()["routines"]
    bob_rows = await routine_rows(sessionmaker, bob.id)
    assert [r.program_day_id for r in bob_rows] == bob_days
    assert (bob_counts["managed"], bob_counts["unmanaged"]) == (2, 0)
    async with signed_in(app, alice) as api:
        await active_program(
            api, sessionmaker, [("Upper A", ["bench-press"]), ("Lower A", ["back-squat"])]
        )
        assert await push(alice.id)() == "pushed"
        new_days = await active_program(
            api, sessionmaker, [("Full", ["bench-press"])], name="Phase 2"
        )
        with capture_logs() as logs:
            assert await push(alice.id)() == "pushed"
        counts = (await api.get("/v1/me/hevy")).json()["routines"]
    assert await routine_rows(sessionmaker, bob.id) == bob_rows
    async with signed_in(app, bob) as api:
        assert (await api.get("/v1/me/hevy")).json()["routines"] == bob_counts
    assert await routines_made(sessionmaker, bob.id) == 2
    assert [r.program_day_id for r in await routine_rows(sessionmaker, alice.id)] == new_days
    assert len(ours(fake_hevy.account_number(1))[1]) == 2  # the old ones stay
    assert len(ours(fake_hevy.account_number(1), "Phase 2")[1]) == 1
    assert (counts["managed"], counts["unmanaged"]) == (1, 2)
    (line,) = [e for e in logs if e["event"] == "hevy_routines_pushed"]
    assert (line["removed"], line["folder"], line["created"]) == (2, "created", 1)


async def test_a_day_removed_leaves_its_routine_unmanaged(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    push: Callable[[int], Run],
    alice: Account,
    bob: Account,
) -> None:
    """Spec item 7: an edit that removes a day removes its row by cascade; its routine stays in
    Hevy and counts as unmanaged; the run after it writes no other routine. bob's counts stay."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    await connect_pushing(sessionmaker, cipher, bob, KEY_2)
    ids = await exercise_ids(sessionmaker)
    days = [("Upper A", ["bench-press"]), ("Lower A", ["back-squat"]), ("Upper B", ["bench-press"])]
    async with signed_in(app, alice) as api:
        day_ids = await active_program(api, sessionmaker, days)
        assert await push(alice.id)() == "pushed"
        async with sessionmaker() as session:
            program_id = await session.scalar(
                select(ProgramDay.program_id).where(ProgramDay.id == day_ids[0])
            )
        planned = {"sets": 3, "rep_min": 8, "rep_max": 12, "rest_seconds": 90}
        body = {
            "name": PROGRAM,
            "goal": "strength",
            "weeks": 8,
            "days": [
                {
                    "name": name,
                    "exercises": [
                        {"exercise_id": ids[slug], "start_weight_kg": 60, **planned}
                        for slug in exercises
                    ],
                }
                for name, exercises in days[:2]
            ],
        }
        edited = await api.put(f"{PROGRAMS}/{program_id}", json=body)
        assert edited.status_code == 200, edited.text
        counts = (await api.get("/v1/me/hevy")).json()["routines"]
        before = await fake_requests(fake_hevy_client)
        assert await push(alice.id)() == "unchanged"
    assert (counts["managed"], counts["unmanaged"]) == (2, 1)
    assert await fake_requests(fake_hevy_client) == before
    assert [r.program_day_id for r in await routine_rows(sessionmaker, alice.id)] == day_ids[:2]
    assert len(ours(fake_hevy.account_number(1))[1]) == 3  # the removed day's stays in Hevy
    async with signed_in(app, bob) as api:
        theirs = (await api.get("/v1/me/hevy")).json()["routines"]
    assert (theirs["managed"], theirs["unmanaged"]) == (0, 0)


async def test_a_change_during_a_run_runs_it_again(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    push: Callable[[int], Run],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
) -> None:
    """A6 (Q11): a program edit committed while the run writes moves alice's data version; the
    job asks for a `Retry` in 5 seconds (`rerun`), and the next run sends the change."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        day_ids = await active_program(api, sessionmaker, [("Upper A", ["bench-press"])])
    store_created = HevyRoutineRepository.store_created

    async def then_edit(self: HevyRoutineRepository, *args: Any) -> None:
        await store_created(self, *args)
        async with sessionmaker.begin() as session:
            await session.execute(
                text("UPDATE program_exercises SET sets = 5 WHERE program_day_id = :day"),
                {"day": day_ids[0]},
            )

    monkeypatch.setattr(HevyRoutineRepository, "store_created", then_edit)
    with capture_logs() as logs, pytest.raises(Retry) as rerun:
        await push(alice.id)()
    assert rerun.value.defer_score == 5_000
    assert [e["user_id"] for e in logs if e["event"] == "hevy_routines_rerun"] == [alice.id]
    monkeypatch.undo()

    assert await push(alice.id)() == "pushed"
    (routine,) = ours(fake_hevy.account_number(1))[1]
    assert len(routine.exercises[0]["sets"]) == 5


async def test_the_lines_hold_counts_and_no_title(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    push: Callable[[int], Run],
    alice: Account,
) -> None:
    """The run's line: its level, event and every field by name; no title, name, note or weight
    in any line of the run."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        await active_program(api, sessionmaker, [("Upper A", ["bench-press", LANDMINE])])
    with capture_logs() as logs:
        assert await push(alice.id)() == "pushed"
    (line,) = [e for e in logs if e["event"] == "hevy_routines_pushed"]
    program_id = line["program_id"]
    assert line == {
        "event": "hevy_routines_pushed",
        "log_level": "info",
        "user_id": alice.id,
        "program_id": program_id,
        "version": 1,
        "days": 1,
        "folder": "created",
        "created": 1,
        "taken": 0,
        "updated": 0,
        "unchanged": 0,
        "removed": 0,
        "templates_created": 1,
        "templates_taken": 0,
        "left_out": 0,
        "refused": 0,
        "relinked": 0,
    }
    words = (PROGRAM, "Upper A", LANDMINE, "Managed by trainsync", "60")
    for entry in logs:
        for value in entry.values():
            assert not any(w in str(value) for w in words), entry


@pytest.mark.parametrize("when", ["at the read", "after the folder"])
async def test_the_off_line_holds_what_the_run_did(
    when: str,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy_client: httpx.AsyncClient,
    push: Callable[[int], Run],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
) -> None:
    """A38 (QA finding 3): the `off` line holds the run's counts, in the fields of the `pushed`
    line. alice activates another program, so the run removes the old days' rows first; switched
    off at the read, it ends there; switched off after the new folder is made, it stops before
    the routine, and the line says the folder was made."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        await active_program(
            api, sessionmaker, [("Upper A", ["bench-press"]), ("Lower A", ["back-squat"])]
        )
        assert await push(alice.id)() == "pushed"
        new_days = await active_program(
            api, sessionmaker, [("Full", ["bench-press"])], name="Phase 2"
        )
    made = when == "after the folder"
    if made:
        store_folder = routine_push._store_folder

        async def then_off(*args: Any) -> None:
            await store_folder(*args)  # committed: the switch goes off after it
            await switch_push(sessionmaker, alice.id, False)

        monkeypatch.setattr(routine_push, "_store_folder", then_off)
    else:
        await switch_push(sessionmaker, alice.id, False)
    before = await fake_requests(fake_hevy_client)

    with capture_logs() as logs:
        assert await push(alice.id)() == "off"

    requests = requests_between(before, await fake_requests(fake_hevy_client))
    assert requests == ({"POST /v1/routine_folders": {"201": 1}} if made else {})
    rows = await routine_rows(sessionmaker, alice.id)
    assert [(r.program_day_id, r.hevy_routine_id) for r in rows] == (
        [(new_days[0], None)] if made else []
    )
    (line,) = [e for e in logs if e["event"] == "hevy_routines_off"]
    assert line == {
        "event": "hevy_routines_off",
        "log_level": "info",
        "user_id": alice.id,
        "folder": "created" if made else "kept",
        "created": 0,
        "taken": 0,
        "updated": 0,
        "unchanged": 0,
        "removed": 2,
        "templates_created": 0,
        "templates_taken": 0,
        "left_out": 0,
        "refused": 0,
        "relinked": 0,
    }


async def test_a_disconnect_between_the_read_and_the_write_writes_nothing(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy_client: httpx.AsyncClient,
    push: Callable[[int], Run],
    monkeypatch: pytest.MonkeyPatch,
    alice: Account,
) -> None:
    """A disconnect after the read: the run's first write finds no live connection (`lock_live`),
    ends `skipped`, writes no row and sends nothing."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        await active_program(api, sessionmaker, [("Upper A", ["bench-press"])])

        async def then_disconnect(*args: Any, **kwargs: Any) -> Any:
            plan = await read_plan(*args, **kwargs)
            assert plan is not None
            assert (await api.delete("/v1/me/hevy")).status_code == 202
            return plan

        read_plan = routine_push.read_plan
        monkeypatch.setattr(routine_push, "read_plan", then_disconnect)
        before = await fake_requests(fake_hevy_client)
        assert await push(alice.id)() == "skipped"
    assert await fake_requests(fake_hevy_client) == before
    assert await routine_rows(sessionmaker, alice.id) == []


# ---------------------------------------------------------------------------------- outcomes


class _Failing(HevyAccess):
    """Every call to Hevy fails with `error`, as the client raises it."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    async def call[T](
        self, user_id: int, request: Callable[[HevyClient, SecretStr], Awaitable[T]]
    ) -> T:
        raise self.error


def _runs(outcome: str) -> float:
    found = REGISTRY.get_sample_value("hevy_sync_total", {"kind": "routines", "outcome": outcome})
    return found or 0.0


@pytest.mark.parametrize(
    ("error", "defer"),
    [
        (HevyRateLimited(NOW + timedelta(seconds=90)), timedelta(seconds=91)),
        (HevyCircuitOpen(NOW + timedelta(seconds=30)), timedelta(seconds=31)),
        (HevyUnavailable("timeout"), timedelta(seconds=60)),
    ],
    ids=["rate limited", "breaker open", "hevy down"],
)
async def test_a_rate_limit_or_the_open_breaker_defers_and_an_outage_waits_a_minute(
    error: Exception,
    defer: timedelta,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy: FakeHevyState,
    push: Callable[[int], Run],
    alice: Account,
) -> None:
    """Plan, "Pacing": the job defers as the other Hevy jobs do (until the window or the breaker
    opens, a second later; a minute after an outage), its line and one count. The rows written
    before the call stay with the folder's marker; the next run settles it and makes one folder."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        day_ids = await active_program(api, sessionmaker, [("Upper A", ["bench-press"])])
    deferred = _runs("deferred")
    ctx = job_ctx(
        sessionmaker, cipher, hevy_client, f"hevy-push:{alice.id}", access=_Failing(error)
    )
    with capture_logs() as logs, pytest.raises(Retry) as raised:
        await hevy_push_routines(ctx, alice.id)

    assert raised.value.defer_score == defer.total_seconds() * 1000
    assert _runs("deferred") - deferred == 1
    (line,) = [e for e in logs if e["event"] == "hevy_routines_deferred"]
    assert {k: v for k, v in line.items() if k != "event"} == {
        "log_level": "info",
        "user_id": alice.id,
        "error": type(error).__name__,
        "resume_at": (NOW + defer).isoformat(),
    }
    (row,) = await routine_rows(sessionmaker, alice.id)
    assert (row.program_day_id, row.hevy_folder_id, row.create_sent_at) == (day_ids[0], None, NOW)
    assert await push(alice.id)() == "pushed"
    assert len(ours(fake_hevy.account_number(1))[0]) == 1


@pytest.mark.parametrize(
    ("case", "outcome"),
    [
        ("hevy off", "paused"),
        ("key refused", "paused"),
        ("disconnecting", "skipped"),
        ("no connection", "skipped"),
    ],
)
async def test_paused_without_a_working_key_and_skipped_without_a_connection(
    case: str,
    outcome: str,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    fake_hevy_client: httpx.AsyncClient,
    alice: Account,
    bob: Account,
) -> None:
    """No request is made and nothing is written: no row, so no marker of a create that was
    never sent. bob, whose push is on and whose key works, is not paused with alice."""
    status = {"key refused": HevyStatus.INVALID, "disconnecting": HevyStatus.DISCONNECTING}
    if case != "no connection":
        await connect_hevy(
            sessionmaker,
            cipher,
            alice.id,
            hevy_user_id=f"hevy-{alice.id}",
            key=KEY_1,
            status=status.get(case, HevyStatus.ACTIVE),
        )
        await switch_push(sessionmaker, alice.id, True)
    await connect_pushing(sessionmaker, cipher, bob, KEY_2)
    async with signed_in(app, alice) as api:
        await active_program(api, sessionmaker, [("Upper A", ["bench-press"])])
    async with signed_in(app, bob) as api:
        await active_program(api, sessionmaker, [("Lower A", ["back-squat"])])
    before = await fake_requests(fake_hevy_client)
    runs = _runs(outcome)
    ctx = job_ctx(
        sessionmaker, cipher, hevy_client, f"hevy-push:{alice.id}", enabled=case != "hevy off"
    )
    with capture_logs() as logs:
        assert await hevy_push_routines(ctx, alice.id) == outcome

    assert await fake_requests(fake_hevy_client) == before
    assert await routine_rows(sessionmaker, alice.id) == []
    assert _runs(outcome) - runs == 1
    (line,) = [e for e in logs if e["event"] == "hevy_routines_paused"]
    assert {k: v for k, v in line.items() if k != "event"} == {
        "log_level": "info",
        "user_id": alice.id,
        "outcome": outcome,
    }
    bobs = job_ctx(sessionmaker, cipher, hevy_client, f"hevy-push:{bob.id}")
    assert await hevy_push_routines(bobs, bob.id) == "pushed"


async def test_an_unexpected_error_fails_the_run_and_is_counted(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
) -> None:
    """Anything else is raised for arq to log, and counted once as `error`."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        await active_program(api, sessionmaker, [("Upper A", ["bench-press"])])
    errors = _runs("error")
    ctx = job_ctx(
        sessionmaker,
        cipher,
        hevy_client,
        f"hevy-push:{alice.id}",
        access=_Failing(RuntimeError("bad")),
    )
    with pytest.raises(RuntimeError):
        await hevy_push_routines(ctx, alice.id)
    assert _runs("error") - errors == 1


# ------------------------------------------------------------------------------- lock order


@contextmanager
def _transactions(engine: AsyncEngine) -> Iterator[list[list[tuple[str, Any]]]]:
    """The statements of each transaction, with their parameters, in the order they were sent
    (one test, one connection at a time)."""
    found: list[list[tuple[str, Any]]] = []

    def begin(*_: Any) -> None:
        found.append([])

    def record(*args: Any) -> None:
        if not found:
            found.append([])
        found[-1].append((args[2], args[3]))  # (connection, cursor, statement, parameters, ...)

    event.listen(engine.sync_engine, "begin", begin)
    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield found
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
        event.remove(engine.sync_engine, "begin", begin)


WRITES = ("INSERT", "UPDATE", "DELETE")


async def test_every_write_of_the_push_takes_the_user_s_connection_first(
    engine: AsyncEngine,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    push: Callable[[int], Run],
    alice: Account,
) -> None:
    """R3 and ADR 0040, "One user's Hevy writers take turns": every transaction of the push that
    writes (the rows, the pacing log, a marker, the folder, the template's link, a routine's
    result) holds alice's connection `FOR NO KEY UPDATE` by its first statement."""
    await connect_pushing(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        old_days = await active_program(
            api, sessionmaker, [("Lower A", ["back-squat"])], name="Old"
        )
        async with sessionmaker.begin() as session:  # a row the run removes: another program's
            await HevyRoutineRepository(session, alice.id).insert_missing(old_days, 1, None)
        await active_program(api, sessionmaker, [("Upper A", ["bench-press", LANDMINE])])
    with _transactions(engine) as transactions:
        assert await push(alice.id)() == "pushed"

    writing = [t for t in transactions if any(s.lstrip().upper().startswith(WRITES) for s, _ in t)]
    for statements in writing:
        first, parameters = statements[0]
        assert "FROM hevy_connections" in first, statements
        assert "FOR NO KEY UPDATE" in first, statements
        assert alice.id in tuple(parameters)
    sent = " ".join(s for t in writing for s, _ in t)
    for write in (
        "DELETE FROM hevy_routines",
        "INSERT INTO hevy_routines",
        "INSERT INTO hevy_exercise_links",
        "UPDATE hevy_connections",
        "UPDATE hevy_routines",
    ):
        assert write in sent, write
