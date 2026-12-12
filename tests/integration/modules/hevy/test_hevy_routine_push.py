"""The routine push against fake_hevy (P9.17, plan part 3; ADR 0040, "Routine push").

alice is on fake account 1 and bob on fake account 2; the job's clock is the fake's, so a marker
and the `created_at` Hevy's list gives compare on one clock. A "kill" is a `BaseException` raised
by the write right after a call, which no `except Exception` catches: the worker stopped between
Hevy's answer and the commit of its result (R1)."""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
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

from fake_hevy.seed import FakeAccount
from fake_hevy.state import FakeHevyState, UnknownReferenceError
from fake_strava.clock import FakeClock
from tests.support.accounts import OWNER_ID, Account, signed_in
from tests.support.hevy import NOW
from tests.support.hevy_connections import KEY_1, KEY_2, connect_hevy
from tests.support.hevy_links import job_ctx, link_template, links_of
from trainsync.core.crypto import TokenCipher
from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.errors import HevyCircuitOpen, HevyRateLimited, HevyUnavailable
from trainsync.modules.hevy import routine_push
from trainsync.modules.hevy.access import HevyAccess
from trainsync.modules.hevy.link_repository import HevyExerciseLinkRepository
from trainsync.modules.hevy.models import HevyConnection, HevyStatus, LinkOrigin
from trainsync.modules.hevy.routine_repository import HevyRoutineRepository, RoutineRow
from trainsync.modules.hevy.tasks import hevy_push_routines, schedule_hevy_routines
from trainsync.modules.training.models import Exercise, ProgramDay
from trainsync.modules.training.repository import ExerciseRepository

PROGRAMS = "/v1/training/programs"
PROGRAM = "Strength Block"
BENCH = "79D0BB3A"
SQUAT = "D04AC939"
LANDMINE = "Zercher Press"  # a custom exercise of alice's; fake_hevy seeds no such template


class _Killed(BaseException):
    """The worker stopped between Hevy's answer and the write of its result."""


Days = list[tuple[str, list[str]]]


async def _exercise_ids(sessionmaker: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    async with sessionmaker() as session:
        repo = ExerciseRepository(session, OWNER_ID)  # built-ins: every user sees them
        found = {slug: await repo.by_slug(slug) for slug in ("bench-press", "back-squat")}
    return {slug: e.id for slug, e in found.items() if e is not None}


async def _program(
    api: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    days: Days,
    name: str = PROGRAM,
) -> list[int]:
    """An active program of these days (exercises by slug, or a custom exercise's name); its day
    ids by place."""
    ids = await _exercise_ids(sessionmaker)
    for _, exercises in days:
        for slug in exercises:
            if slug not in ids:
                body = {"name": slug, "primary_muscle": "shoulders", "equipment": "barbell"}
                made = await api.post("/v1/training/exercises", json=body)
                assert made.status_code == 201, made.text
                ids[slug] = made.json()["id"]
    body = {
        "name": name,
        "goal": "strength",
        "weeks": 8,
        "days": [
            {
                "name": day,
                "exercises": [
                    {
                        "exercise_id": ids[e],
                        "sets": 3,
                        "rep_min": 8,
                        "rep_max": 12,
                        "rest_seconds": 90,
                        "start_weight_kg": 60,
                    }
                    for e in exercises
                ],
            }
            for day, exercises in days
        ],
    }
    created = await api.post(PROGRAMS, json=body)
    assert created.status_code == 201, created.text
    program_id = created.json()["id"]
    assert (await api.post(f"{PROGRAMS}/{program_id}/activate")).status_code == 200
    async with sessionmaker() as session:
        found = await session.scalars(
            select(ProgramDay.id)
            .where(ProgramDay.program_id == program_id)
            .order_by(ProgramDay.day_index)
        )
        return list(found)


async def _connect(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    user: Account,
    key: str,
    *,
    push: bool = True,
) -> None:
    await connect_hevy(sessionmaker, cipher, user.id, hevy_user_id=f"hevy-{user.id}", key=key)
    await _switch(sessionmaker, user.id, push)


async def _switch(sessionmaker: async_sessionmaker[AsyncSession], user_id: int, on: bool) -> None:
    async with sessionmaker.begin() as session:
        await session.execute(
            update(HevyConnection).where(HevyConnection.user_id == user_id).values(push_routines=on)
        )


async def _rows(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> list[RoutineRow]:
    async with sessionmaker() as session:
        rows = await HevyRoutineRepository(session, user_id).rows()
    return [rows[k] for k in sorted(rows)]


async def _made(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> int:
    async with sessionmaker() as session:
        found = await session.get(HevyConnection, user_id, populate_existing=True)
        assert found is not None
        return found.routines_created


async def _requests(fake: httpx.AsyncClient) -> dict[str, dict[str, int]]:
    """fake_hevy's answers by endpoint and status."""
    stats: dict[str, dict[str, int]] = (await fake.get("/_control/stats")).json()["requests"]
    return stats


def _diff(
    before: dict[str, dict[str, int]], after: dict[str, dict[str, int]]
) -> dict[str, dict[str, int]]:
    """The answers between two reads of the stats."""
    found: dict[str, dict[str, int]] = {}
    for endpoint, statuses in after.items():
        for status, count in statuses.items():
            new = count - before.get(endpoint, {}).get(status, 0)
            if new:
                found.setdefault(endpoint, {})[status] = new
    return found


def _ours(account: FakeAccount, title: str = PROGRAM) -> tuple[list[int], list[Any]]:
    """The account's folders with this title, and the routines in them, as the fake keeps them."""
    folders = [f.id for f in account.folders.values() if f.title == title]
    routines = [r for r in account.routines.values() if r.folder_id in folders]
    return folders, routines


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
    await _connect(sessionmaker, cipher, alice, KEY_1)
    await _connect(sessionmaker, cipher, bob, KEY_2)
    days = [("Upper A", ["bench-press"]), ("Lower A", ["back-squat"]), ("Upper B", ["bench-press"])]
    async with signed_in(app, alice) as api:
        day_ids = await _program(api, sessionmaker, days)
    bob_before = len(fake_hevy.account_number(2).routines), len(fake_hevy.account_number(2).folders)

    assert await push(alice.id)() == "pushed"

    folders, routines = _ours(fake_hevy.account_number(1))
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
    rows = await _rows(sessionmaker, alice.id)
    assert [r.program_day_id for r in rows] == day_ids
    assert [r.hevy_routine_id for r in rows] == [by_title[d].id for d, _ in days]
    assert {r.hevy_folder_id for r in rows} == {folders[0]}
    assert all(r.payload_hash is not None and len(r.payload_hash) == 32 for r in rows)
    assert {(r.program_version, r.create_sent_at, r.last_error) for r in rows} == {(1, None, None)}
    assert await _made(sessionmaker, alice.id) == 3
    after = len(fake_hevy.account_number(2).routines), len(fake_hevy.account_number(2).folders)
    assert after == bob_before
    assert await _rows(sessionmaker, bob.id) == []


async def test_a_second_push_with_nothing_changed_makes_no_hevy_call(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy_client: httpx.AsyncClient,
    push: Callable[[int], Run],
    alice: Account,
) -> None:
    """Acceptance row 2: the second run reads no list and writes nothing at Hevy."""
    await _connect(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        await _program(api, sessionmaker, [("Upper A", ["bench-press"]), ("Lower A", [LANDMINE])])
    assert await push(alice.id)() == "pushed"
    before = await _requests(fake_hevy_client)

    with capture_logs() as logs:
        assert await push(alice.id)() == "unchanged"

    assert await _requests(fake_hevy_client) == before
    (line,) = [e for e in logs if e["event"] == "hevy_routines_pushed"]
    assert (line["created"], line["updated"], line["unchanged"]) == (0, 0, 2)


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
    """Acceptance row 4b: with the switch off the job, run after an activation, an edit and the
    daily cron, makes no request and writes no row; switched on, the next run makes them. The
    switch is read again before each write: switched off after the folder, no routine is sent."""
    await _connect(sessionmaker, cipher, alice, KEY_1, push=when == "after the folder")
    async with signed_in(app, alice) as api:
        day_ids = await _program(api, sessionmaker, [("Upper A", ["bench-press"])])
        before = await _requests(fake_hevy_client)
        if when == "after the folder":
            store_folder = routine_push._store_folder

            async def then_off(*args: Any) -> None:
                await store_folder(*args)  # committed: the switch goes off after it
                await _switch(sessionmaker, alice.id, False)

            monkeypatch.setattr(routine_push, "_store_folder", then_off)
            assert await push(alice.id)() == "off"
            requests = _diff(before, await _requests(fake_hevy_client))
            assert requests == {"POST /v1/routine_folders": {"201": 1}}
            assert [r.hevy_routine_id for r in await _rows(sessionmaker, alice.id)] == [None]
            return
        assert await push(alice.id)() == "off"
    async with sessionmaker.begin() as session:  # an edit of the program
        await session.execute(
            text("UPDATE program_exercises SET sets = 4 WHERE program_day_id = :day"),
            {"day": day_ids[0]},
        )
    assert await push(alice.id)() == "off"
    fake_clock.set(fake_clock.now().replace(hour=alice.id % 24))
    queue = _Recording()
    ctx = job_ctx(sessionmaker, cipher, None, "cron", clock=fake_clock.now, queue=queue)  # type: ignore[arg-type]
    assert await schedule_hevy_routines(ctx) == 0
    assert queue.pushes == []
    assert _diff(before, await _requests(fake_hevy_client)) == {}
    assert await _rows(sessionmaker, alice.id) == []

    await _switch(sessionmaker, alice.id, True)
    assert await push(alice.id)() == "pushed"
    assert [r.program_day_id for r in await _rows(sessionmaker, alice.id)] == day_ids
    assert len(_ours(fake_hevy.account_number(1))[1]) == 1


class _Recording:
    def __init__(self) -> None:
        self.pushes: list[int] = []

    async def enqueue_hevy_push_routines(self, user_id: int) -> bool:
        self.pushes.append(user_id)
        return True


async def test_the_cron_queues_the_hour_s_users_with_push_on(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_clock: FakeClock,
    alice: Account,
    bob: Account,
) -> None:
    """The daily run: this hour's bucket (`user_id % 24`), push on and `active` only; nothing
    while Hevy is off; its line."""
    await _connect(sessionmaker, cipher, alice, KEY_1)
    await _connect(sessionmaker, cipher, bob, KEY_2, push=False)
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
        sessionmaker, cipher, None, "cron", clock=fake_clock.now, queue=_Recording(), enabled=False
    )  # type: ignore[arg-type]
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
    await _connect(sessionmaker, cipher, alice, KEY_1)
    days = [(f"Day {n}", ["bench-press"]) for n in range(1, 8)]
    async with signed_in(app, alice) as api:
        day_ids = await _program(api, sessionmaker, days)
    assert await push(alice.id)() == "pushed"
    before = await _requests(fake_hevy_client)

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
    assert _diff(before, await _requests(fake_hevy_client)) == {
        "PUT /v1/routines/{routine_id}": {"200": 20}
    }

    fake_clock.advance(301)
    assert await push(alice.id)() == "pushed"
    assert _diff(before, await _requests(fake_hevy_client)) == {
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
    await _connect(sessionmaker, cipher, alice, KEY_1)
    await _connect(sessionmaker, cipher, bob, KEY_2)
    async with signed_in(app, alice) as api:
        await _program(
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
    before = await _requests(fake_hevy_client)

    assert await push(alice.id)() == "pushed"

    listed = {
        "folder-killed": "GET /v1/routine_folders",
        "routine-killed": "GET /v1/routines",
        "template-killed": "GET /v1/exercise_templates",
        "routine-answer-lost": "GET /v1/routines",
    }[case]
    requests = _diff(before, await _requests(fake_hevy_client))
    assert requests[listed] == {"200": 1}
    # A routine taken from the list has no hash: trainsync's content is written into it at once.
    taken = {"routine-killed", "routine-answer-lost"}
    assert requests.get("PUT /v1/routines/{routine_id}") == ({"200": 1} if case in taken else None)
    for _ in range(2):
        assert await push(alice.id)() == "unchanged"
    account = fake_hevy.account_number(1)
    folders, routines = _ours(account)
    assert len(folders) == 1
    assert sorted(r.title for r in routines) == ["Lower A", "Upper A"]
    assert [t.title for t in account.templates.values()].count(LANDMINE) == 1
    rows = await _rows(sessionmaker, alice.id)
    assert {r.hevy_routine_id for r in rows} == {r.id for r in routines}
    assert {r.hevy_folder_id for r in rows} == set(folders)
    assert await _made(sessionmaker, alice.id) == 2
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
    await _connect(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        day_ids = await _program(api, sessionmaker, [("Upper A", ["bench-press"])])
        assert await push(alice.id)() == "pushed"
        (row,) = await _rows(sessionmaker, alice.id)
        assert row.hevy_routine_id is not None
        del fake_hevy.account_number(1).routines[row.hevy_routine_id]
        async with sessionmaker.begin() as session:
            await session.execute(
                text("UPDATE program_exercises SET sets = 4 WHERE program_day_id = :day"),
                {"day": day_ids[0]},
            )

        assert await push(alice.id)() == "pushed"

        (again,) = await _rows(sessionmaker, alice.id)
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
    await _connect(sessionmaker, cipher, alice, KEY_1)
    bench = (await _exercise_ids(sessionmaker))["bench-press"]
    await link_template(
        sessionmaker, alice.id, "NOT-AT-HEVY", origin=LinkOrigin.MANUAL, exercise_id=bench
    )
    async with signed_in(app, alice) as api:
        day_ids = await _program(api, sessionmaker, [("Upper A", ["bench-press"])])
    with capture_logs() as logs:
        assert await push(alice.id)() == "pushed"
    (row,) = await _rows(sessionmaker, alice.id)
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
    before = await _requests(fake_hevy_client)
    assert await push(alice.id)() == "unchanged"
    assert await _requests(fake_hevy_client) == before

    async with sessionmaker.begin() as session:
        await session.execute(
            text("UPDATE program_exercises SET sets = 4 WHERE program_day_id = :day"),
            {"day": day_ids[0]},
        )
    assert await push(alice.id)() == "pushed"
    assert _diff(before, await _requests(fake_hevy_client)) == {"POST /v1/routines": {"400": 1}}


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
    await _connect(sessionmaker, cipher, alice, KEY_1)
    await _connect(sessionmaker, cipher, bob, KEY_2)
    async with signed_in(app, alice) as api:
        await _program(api, sessionmaker, [("Upper A", [LANDMINE])])
    assert await push(alice.id)() == "pushed"
    assert await push(alice.id)() == "unchanged"

    made = [t for t in fake_hevy.account_number(1).templates.values() if t.title == LANDMINE]
    assert [(t.type, t.primary_muscle_group, t.equipment, t.is_custom) for t in made] == [
        ("weight_reps", "shoulders", "barbell", True)
    ]
    links = await links_of(sessionmaker, alice.id)
    assert (links[made[0].id]["origin"], links[made[0].id]["hevy_title"]) == ("pushed", LANDMINE)
    (routine,) = _ours(fake_hevy.account_number(1))[1]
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
    await _connect(sessionmaker, cipher, alice, KEY_1)

    def refuse(*_: Any, **__: Any) -> str:
        raise UnknownReferenceError("exercise_type")

    monkeypatch.setattr(fake_hevy, "create_template", refuse)
    async with signed_in(app, alice) as api:
        await _program(
            api, sessionmaker, [("Upper A", ["bench-press", LANDMINE]), ("Extra", [LANDMINE])]
        )
    async with sessionmaker() as session:
        custom = await session.scalar(
            select(Exercise.id).where(Exercise.user_id == alice.id, Exercise.name == LANDMINE)
        )
    with capture_logs() as logs:
        assert await push(alice.id)() == "pushed"

    upper, extra = await _rows(sessionmaker, alice.id)
    assert upper.last_error == f"template_failed:{custom}"
    assert (extra.hevy_routine_id, extra.last_error) == (None, "no_exercises")
    (routine,) = _ours(fake_hevy.account_number(1))[1]
    assert [e["exercise_template_id"] for e in routine.exercises] == [BENCH]
    (warning,) = [e for e in logs if e["event"] == "hevy_template_refused"]
    assert (warning["log_level"], warning["exercise_id"], warning["status"]) == (
        "warning",
        custom,
        400,
    )


async def test_another_program_activated_leaves_the_routines_unmanaged(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    fake_hevy: FakeHevyState,
    push: Callable[[int], Run],
    alice: Account,
) -> None:
    """Spec item 7: the run removes the rows of the old program's days (their routines stay in
    Hevy) and makes a new folder and routines; `GET /v1/me/hevy` counts the old ones unmanaged."""
    await _connect(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        await _program(
            api, sessionmaker, [("Upper A", ["bench-press"]), ("Lower A", ["back-squat"])]
        )
        assert await push(alice.id)() == "pushed"
        new_days = await _program(api, sessionmaker, [("Full", ["bench-press"])], name="Phase 2")
        with capture_logs() as logs:
            assert await push(alice.id)() == "pushed"
        counts = (await api.get("/v1/me/hevy")).json()["routines"]
    assert [r.program_day_id for r in await _rows(sessionmaker, alice.id)] == new_days
    assert len(_ours(fake_hevy.account_number(1))[1]) == 2  # the old ones stay
    assert len(_ours(fake_hevy.account_number(1), "Phase 2")[1]) == 1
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
    await _connect(sessionmaker, cipher, alice, KEY_1)
    await _connect(sessionmaker, cipher, bob, KEY_2)
    ids = await _exercise_ids(sessionmaker)
    days = [("Upper A", ["bench-press"]), ("Lower A", ["back-squat"]), ("Upper B", ["bench-press"])]
    async with signed_in(app, alice) as api:
        day_ids = await _program(api, sessionmaker, days)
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
        before = await _requests(fake_hevy_client)
        assert await push(alice.id)() == "unchanged"
    assert (counts["managed"], counts["unmanaged"]) == (2, 1)
    assert await _requests(fake_hevy_client) == before
    assert [r.program_day_id for r in await _rows(sessionmaker, alice.id)] == day_ids[:2]
    assert len(_ours(fake_hevy.account_number(1))[1]) == 3  # the removed day's stays in Hevy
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
    await _connect(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        day_ids = await _program(api, sessionmaker, [("Upper A", ["bench-press"])])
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
    (routine,) = _ours(fake_hevy.account_number(1))[1]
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
    await _connect(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        await _program(api, sessionmaker, [("Upper A", ["bench-press", LANDMINE])])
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
    }
    words = (PROGRAM, "Upper A", LANDMINE, "Managed by trainsync", "60")
    for entry in logs:
        for value in entry.values():
            assert not any(w in str(value) for w in words), entry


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
    await _connect(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        await _program(api, sessionmaker, [("Upper A", ["bench-press"])])

        async def then_disconnect(*args: Any, **kwargs: Any) -> Any:
            plan = await read_plan(*args, **kwargs)
            assert plan is not None
            assert (await api.delete("/v1/me/hevy")).status_code == 202
            return plan

        read_plan = routine_push.read_plan
        monkeypatch.setattr(routine_push, "read_plan", then_disconnect)
        before = await _requests(fake_hevy_client)
        assert await push(alice.id)() == "skipped"
    assert await _requests(fake_hevy_client) == before
    assert await _rows(sessionmaker, alice.id) == []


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
    await _connect(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        day_ids = await _program(api, sessionmaker, [("Upper A", ["bench-press"])])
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
    (row,) = await _rows(sessionmaker, alice.id)
    assert (row.program_day_id, row.hevy_folder_id, row.create_sent_at) == (day_ids[0], None, NOW)
    assert await push(alice.id)() == "pushed"
    assert len(_ours(fake_hevy.account_number(1))[0]) == 1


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
        await _switch(sessionmaker, alice.id, True)
    await _connect(sessionmaker, cipher, bob, KEY_2)
    async with signed_in(app, alice) as api:
        await _program(api, sessionmaker, [("Upper A", ["bench-press"])])
    async with signed_in(app, bob) as api:
        await _program(api, sessionmaker, [("Lower A", ["back-squat"])])
    before = await _requests(fake_hevy_client)
    runs = _runs(outcome)
    ctx = job_ctx(
        sessionmaker, cipher, hevy_client, f"hevy-push:{alice.id}", enabled=case != "hevy off"
    )
    with capture_logs() as logs:
        assert await hevy_push_routines(ctx, alice.id) == outcome

    assert await _requests(fake_hevy_client) == before
    assert await _rows(sessionmaker, alice.id) == []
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
    await _connect(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        await _program(api, sessionmaker, [("Upper A", ["bench-press"])])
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
    await _connect(sessionmaker, cipher, alice, KEY_1)
    async with signed_in(app, alice) as api:
        old_days = await _program(api, sessionmaker, [("Lower A", ["back-squat"])], name="Old")
        async with sessionmaker.begin() as session:  # a row the run removes: another program's
            await HevyRoutineRepository(session, alice.id).insert_missing(old_days, 1, None)
        await _program(api, sessionmaker, [("Upper A", ["bench-press", LANDMINE])])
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
