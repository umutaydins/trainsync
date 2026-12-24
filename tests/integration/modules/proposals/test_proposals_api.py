"""P9.5, ADR 0045: `/v1/proposals`, the caller's proposals, and approving or rejecting one.

The proposals are written by hand in the form the weekly review stores. Two users throughout
(ADR 0035): Bob has the same program and a pending proposal of his own, and whatever Alice does
leaves his rows as they were.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from tests.support.accounts import OWNER_ID, Account, create_user, signed_in
from tests.support.hevy_connections import queued
from tests.support.proposals import SUNDAY, add_proposal, sets_change, volume_reason
from trainsync.core.jobs import ArqJobQueue
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.proposals.models import Proposal
from trainsync.modules.proposals.repository import ProposalRepository
from trainsync.modules.training.models import Program
from trainsync.modules.training.repository import ExerciseRepository, ProgramRepository

NOW = datetime(2026, 12, 13, 20, 37, 5, tzinfo=UTC)
PROPOSALS = "/v1/proposals"
PROGRAMS = "/v1/training/programs"
SLUGS = ("bench-press", "barbell-row", "back-squat", "dumbbell-curl", "hammer-curl")
MISSING = 999_999


async def _app(settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(settings)
    app.state.clock = lambda: NOW
    async with LifespanManager(app):
        yield app


@pytest.fixture
async def app(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    async for app in _app(integration_settings):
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
        found = [await repo.by_slug(slug) for slug in SLUGS]
    return {e.slug: e.id for e in found if e is not None}


async def _ok(response: httpx.Response, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


def _planned(exercise_id: int, sets: int, rep_min: int, rep_max: int, kg: float) -> dict[str, Any]:
    return {
        "exercise_id": exercise_id,
        "sets": sets,
        "rep_min": rep_min,
        "rep_max": rep_max,
        "rest_seconds": 90,
        "start_weight_kg": kg,
        "progression": "double",
    }


def _body(ids: dict[str, int]) -> dict[str, Any]:
    """Two days of two exercises: version 1 of every program here."""
    upper = [_planned(ids["bench-press"], 5, 5, 5, 60), _planned(ids["barbell-row"], 3, 8, 10, 80)]
    lower = [
        _planned(ids["back-squat"], 3, 5, 8, 100),
        _planned(ids["dumbbell-curl"], 3, 10, 15, 12),
    ]
    return {
        "name": "Upper/Lower",
        "goal": "strength",
        "weeks": 8,
        "days": [{"name": "Upper", "exercises": upper}, {"name": "Lower", "exercises": lower}],
    }


def _changes(ids: dict[str, int]) -> list[dict[str, Any]]:
    """Seven changes of that program, in the order of its diff, for four reasons."""
    curl = _planned(ids["dumbbell-curl"], 3, 10, 15, 12)
    hammer = {**curl, "exercise_id": ids["hammer-curl"], "start_weight_kg": None}
    swap = {"day_index": 1, "position": 1, "before": curl, "after": hammer}
    bench = {"day_index": 0, "position": 0, "exercise_id": ids["bench-press"]}
    row = {"day_index": 0, "position": 1, "exercise_id": ids["barbell-row"]}
    squat = {"day_index": 1, "position": 0, "exercise_id": ids["back-squat"]}
    five, eight = {"rep_min": 5, "rep_max": 5}, {"rep_min": 8, "rep_max": 8}
    found: list[tuple[int, dict[str, Any]]] = [
        (0, {"type": "sets_changed", **bench, "before": 5, "after": 4}),
        (0, {"type": "reps_changed", **bench, "before": five, "after": eight}),
        (0, {"type": "weight_changed", **bench, "before": 60, "after": 72.5}),
        (1, {"type": "weight_changed", **row, "before": 80, "after": 105}),
        (2, {"type": "exercise_swapped", **swap}),
        (3, {"type": "sets_changed", **squat, "before": 3, "after": 2}),
        (3, {"type": "weight_changed", **squat, "before": 100, "after": 90}),
    ]
    # 100 to 105 kg on the row is 5 % of its working weight: the one minor change.
    return [{"change": c, "reason": reason, "minor": reason == 1} for reason, c in found]


def _reasons(ids: dict[str, int]) -> list[dict[str, Any]]:
    return [
        {
            "rule": "stalled_lift",
            "atomic": False,
            "exercise_id": ids["bench-press"],
            "weight_kg": 80,
            "reps": [[5, 5, 5, 5, 5]] * 3,
            "action": "reps",
            "to_kg": 72.5,
        },
        {
            "rule": "overperformance",
            "atomic": False,
            "exercise_id": ids["barbell-row"],
            "rep_max": 10,
            "reps": [[12, 12, 12], [13, 12, 12]],
            "from_kg": 100,
            "to_kg": 105,
        },
        {
            "rule": "stalled_lift",
            "atomic": False,
            "exercise_id": ids["dumbbell-curl"],
            "weight_kg": 12,
            "reps": [[12, 11, 10]] * 3,
            "action": "swap",
        },
        {
            "rule": "deload",
            "atomic": False,
            "exercise_id": ids["back-squat"],
            "trigger": "missed_rep_min",
            "rep_min": 5,
            "reps": [[5, 5, 4], [5, 4, 4]],
            "from_kg": 100,
            "to_kg": 90,
        },
    ]


@dataclass(frozen=True)
class Proposed:
    """A user's program in version 1 with one pending proposal for it."""

    program: int
    proposal: int


async def _propose(
    api: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    account: Account,
    ids: dict[str, int],
    changes: list[dict[str, Any]] | None = None,
    reasons: list[dict[str, Any]] | None = None,
    *,
    active: bool = True,
) -> Proposed:
    program = (await _ok(await api.post(PROGRAMS, json=_body(ids)), 201))["id"]
    if active:
        await _ok(await api.post(f"{PROGRAMS}/{program}/activate"))
    proposal = await add_proposal(
        sessionmaker,
        account.id,
        program,
        _changes(ids) if changes is None else changes,
        _reasons(ids) if reasons is None else reasons,
    )
    return Proposed(program, proposal)


async def _state(api: httpx.AsyncClient, of: Proposed) -> list[dict[str, Any]]:
    """The program with its days, its versions and the proposal, as the user reads them."""
    return [
        await _ok(await api.get(path))
        for path in (
            f"{PROGRAMS}/{of.program}",
            f"{PROGRAMS}/{of.program}/versions",
            f"{PROPOSALS}/{of.proposal}",
        )
    ]


async def _made(api: httpx.AsyncClient, of: Proposed) -> list[dict[str, Any]]:
    """The changes from version 1 to version 2, as the program's own diff reads them."""
    params = {"from": 1, "to": 2}
    answer = await _ok(await api.get(f"{PROGRAMS}/{of.program}/diff", params=params))
    changes: list[dict[str, Any]] = answer["changes"]
    return changes


async def _row(sessionmaker: async_sessionmaker[AsyncSession], proposal_id: int) -> Proposal:
    async with sessionmaker() as session:
        row = await session.get(Proposal, proposal_id)
    assert row is not None
    return row


# ---------------------------------------------------------------- approve and reject


async def test_approve_all_writes_one_engine_version(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        proposed = await _propose(mine, sessionmaker, alice, ids)
        bobs = await _propose(theirs, sessionmaker, bob, ids)
        before = await _state(theirs, bobs)
        answer = await _ok(await mine.post(f"{PROPOSALS}/{proposed.proposal}/approve", json={}))
        program, versions, stored = await _state(mine, proposed)
        made = await _made(mine, proposed)
        assert await _state(theirs, bobs) == before

    assert [(v["version"], v["change_source"], v["reason"]) for v in versions["items"]] == [
        (2, "engine", "stalled_lift, overperformance, deload"),
        (1, "user", None),
    ]
    assert program["version"] == 2
    assert made == [c["change"] for c in _changes(ids)]
    assert (answer["status"], answer["applied_version"], answer["stale"]) == ("approved", 2, False)
    assert answer["decided_at"] == "2026-12-13T20:37:05Z"
    assert [c["applied"] for c in answer["changes"]] == [True] * 7
    assert stored == answer
    assert (await _row(sessionmaker, proposed.proposal)).applied_changes == [0, 1, 2, 3, 4, 5, 6]


@pytest.mark.parametrize(
    ("selected", "reason"),
    [
        pytest.param([3], "overperformance", id="one dose change"),
        # Named in another order than the proposal's: the version and the row hold the latter.
        pytest.param([6, 4], "stalled_lift, deload", id="a swap and a weight of two exercises"),
    ],
)
async def test_approve_a_subset_applies_only_those(
    selected: list[int],
    reason: str,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        proposed = await _propose(mine, sessionmaker, alice, ids)
        bobs = await _propose(theirs, sessionmaker, bob, ids)
        before = await _state(theirs, bobs)
        approve = f"{PROPOSALS}/{proposed.proposal}/approve"
        answer = await _ok(await mine.post(approve, json={"changes": selected}))
        _, versions, stored = await _state(mine, proposed)
        made = await _made(mine, proposed)
        assert await _state(theirs, bobs) == before

    chosen = sorted(selected)
    assert made == [_changes(ids)[i]["change"] for i in chosen]
    newest = versions["items"][0]
    assert (newest["version"], newest["change_source"], newest["reason"]) == (2, "engine", reason)
    assert [c["index"] for c in answer["changes"]] == list(range(7))
    assert [c["index"] for c in answer["changes"] if c["applied"]] == chosen
    assert stored == answer
    assert (await _row(sessionmaker, proposed.proposal)).applied_changes == chosen


@pytest.mark.parametrize(
    ("body", "note"),
    [
        pytest.param({"note": "Not this week"}, "Not this week", id="with a note"),
        pytest.param({}, None, id="an empty body"),
        pytest.param(None, None, id="no body"),
    ],
)
async def test_reject_changes_nothing(
    body: dict[str, Any] | None,
    note: str | None,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        proposed = await _propose(mine, sessionmaker, alice, ids)
        bobs = await _propose(theirs, sessionmaker, bob, ids)
        before = await _state(theirs, bobs)
        program, versions, pending = await _state(mine, proposed)
        answer = await _ok(await mine.post(f"{PROPOSALS}/{proposed.proposal}/reject", json=body))
        after = await _state(mine, proposed)
        assert await _state(theirs, bobs) == before

    assert after == [program, versions, answer]
    assert answer == {
        **pending,
        "status": "rejected",
        "note": note,
        "decided_at": "2026-12-13T20:37:05Z",
    }
    assert not any(c["applied"] for c in answer["changes"])


# ---------------------------------------------------------------- refusals


async def test_another_user_s_proposal_answers_as_a_missing_one(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        proposed = await _propose(mine, sessionmaker, alice, ids)
        bobs = await _propose(theirs, sessionmaker, bob, ids)
        before = [await _state(mine, proposed), await _state(theirs, bobs)]
        for proposal in (bobs.proposal, MISSING):
            for answer in (
                await mine.get(f"{PROPOSALS}/{proposal}"),
                await mine.post(f"{PROPOSALS}/{proposal}/approve", json={}),
                await mine.post(f"{PROPOSALS}/{proposal}/reject"),
            ):
                assert (answer.status_code, answer.json()) == (
                    404,
                    {"detail": "proposal not found"},
                )
        assert [await _state(mine, proposed), await _state(theirs, bobs)] == before


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("approve", "approve"),
        ("reject", "approve"),
        ("approve", "reject"),
        ("reject", "reject"),
    ],
)
async def test_a_proposal_is_decided_once(
    first: str,
    second: str,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        proposed = await _propose(mine, sessionmaker, alice, ids)
        bobs = await _propose(theirs, sessionmaker, bob, ids)
        url = f"{PROPOSALS}/{proposed.proposal}"
        # One change of seven, so that a second approval would have something left to write.
        bodies = {"approve": {"changes": [3]}, "reject": {"note": "no"}}
        await _ok(await mine.post(f"{url}/{first}", json=bodies[first]))
        before = [await _state(mine, proposed), await _state(theirs, bobs)]
        bodies = {"approve": {"changes": [0]}, "reject": {"note": "again"}}
        refused = await mine.post(f"{url}/{second}", json=bodies[second])
        assert [await _state(mine, proposed), await _state(theirs, bobs)] == before
    assert (refused.status_code, refused.json()) == (409, {"detail": "proposal_decided"})


async def test_a_stale_proposal_can_only_be_rejected(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    """Alice edits her program after the proposal was made: nothing of it is written over."""
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        proposed = await _propose(mine, sessionmaker, alice, ids)
        bobs = await _propose(theirs, sessionmaker, bob, ids)
        url = f"{PROPOSALS}/{proposed.proposal}"
        assert (await _ok(await mine.get(url)))["stale"] is False
        edited = {**_body(ids), "weeks": 10}  # the changes themselves would still fit
        await _ok(await mine.put(f"{PROGRAMS}/{proposed.program}", json=edited))
        before = [await _state(mine, proposed), await _state(theirs, bobs)]
        assert (before[0][2]["stale"], before[1][2]["stale"]) == (True, False)
        refused = await mine.post(f"{url}/approve", json={})
        assert [await _state(mine, proposed), await _state(theirs, bobs)] == before
        rejected = await _ok(await mine.post(f"{url}/reject"))
    assert (refused.status_code, refused.json()) == (409, {"detail": "proposal_stale"})
    assert (rejected["status"], rejected["stale"]) == ("rejected", False)


async def _refused(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    users: tuple[Account, Account],
    ids: dict[str, int],
    body: dict[str, Any],
    changes: list[dict[str, Any]] | None = None,
    reasons: list[dict[str, Any]] | None = None,
) -> httpx.Response:
    """Alice's approval of a pending proposal with this body, which must write nothing."""
    alice, bob = users
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        proposed = await _propose(mine, sessionmaker, alice, ids, changes, reasons)
        bobs = await _propose(theirs, sessionmaker, bob, ids)
        before = [await _state(mine, proposed), await _state(theirs, bobs)]
        answer = await mine.post(f"{PROPOSALS}/{proposed.proposal}/approve", json=body)
        assert [await _state(mine, proposed), await _state(theirs, bobs)] == before
    return answer


async def test_a_change_the_proposal_does_not_hold_is_refused(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    """It holds seven, 0 to 6."""
    answer = await _refused(app, sessionmaker, (alice, bob), ids, {"changes": [0, 7]})
    assert (answer.status_code, answer.json()) == (422, {"detail": "unknown_change"})


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"changes": [0, 0]}, id="a repeated change"),
        pytest.param({"changes": []}, id="an empty selection"),
        pytest.param({"changes": [-1]}, id="a negative index"),
        pytest.param({"chnages": [0]}, id="a misspelt field"),
    ],
)
async def test_a_body_that_is_no_selection_is_refused(
    body: dict[str, Any],
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    """The body's own `422`, with the list of errors; none of them approves everything."""
    answer = await _refused(app, sessionmaker, (alice, bob), ids, body)
    assert answer.status_code == 422, answer.text
    assert isinstance(answer.json()["detail"], list)


def _group(ids: dict[str, int]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """A program made again with one day less: two changes that go together."""
    lower = {**_body(ids)["days"][1], "weekday": None, "start_time": None}
    removed = {"type": "day_removed", "day_index": 1, "day": lower}
    changes = [
        sets_change(ids["bench-press"], 5, 4),
        {"change": removed, "reason": 0, "minor": False},
    ]
    weeks = [
        {"week_start": "2026-11-30", "planned": 2, "done": 1},
        {"week_start": "2026-12-07", "planned": 2, "done": 0},
    ]
    reason = {
        "rule": "low_adherence",
        "atomic": True,
        "weeks": weeks,
        "action": "fewer_days",
        "days_per_week": 2,
    }
    return changes, [reason]


@pytest.mark.parametrize("part", [[0], [1]])
async def test_a_part_of_an_atomic_group_is_refused(
    part: list[int],
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    body = {"changes": part}
    answer = await _refused(app, sessionmaker, (alice, bob), ids, body, *_group(ids))
    assert (answer.status_code, answer.json()) == (422, {"detail": "incomplete_group"})


@pytest.mark.parametrize("body", [{}, {"changes": [1, 0]}], ids=["all", "each by its index"])
async def test_an_atomic_group_is_approved_whole(
    body: dict[str, Any],
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    ids: dict[str, int],
) -> None:
    changes, reasons = _group(ids)
    async with signed_in(app, alice) as mine:
        proposed = await _propose(mine, sessionmaker, alice, ids, changes, reasons)
        answer = await _ok(await mine.post(f"{PROPOSALS}/{proposed.proposal}/approve", json=body))
        assert await _made(mine, proposed) == [c["change"] for c in changes]
        program = await _ok(await mine.get(f"{PROGRAMS}/{proposed.program}"))
    assert (answer["status"], program["days_per_week"]) == ("approved", 1)


@pytest.mark.parametrize(
    ("before", "after", "day"),
    [
        pytest.param(5, 4, 5, id="a day the program lacks"),
        pytest.param(4, 3, 0, id="another value than the program has"),
        pytest.param(5, 11, 0, id="beyond a program's limits"),
    ],
)
async def test_a_selection_the_program_cannot_take_is_refused(
    before: int,
    after: int,
    day: int,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    """No rule makes such a change: the approval checks that the new version's diff is exactly
    the selection, and that the program routes would take the content."""
    changes = [sets_change(ids["bench-press"], before, after, day=day)]
    users = (alice, bob)
    answer = await _refused(app, sessionmaker, users, ids, {}, changes, [volume_reason()])
    assert (answer.status_code, answer.json()) == (422, {"detail": "selection_not_applicable"})


async def test_an_exercise_the_user_cannot_see_is_refused(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    async with signed_in(app, bob) as theirs:
        custom = {"name": "Landmine Press", "primary_muscle": "chest", "equipment": "barbell"}
        bobs = (await _ok(await theirs.post("/v1/training/exercises", json=custom), 201))["id"]
    bench = _body(ids)["days"][0]["exercises"][0]
    swap = {"before": bench, "after": {**bench, "exercise_id": bobs}}
    change = {"type": "exercise_swapped", "day_index": 0, "position": 0, **swap}
    changes = [{"change": change, "reason": 0, "minor": False}]
    users = (alice, bob)
    answer = await _refused(app, sessionmaker, users, ids, {}, changes, [volume_reason()])
    assert (answer.status_code, answer.json()) == (
        400,
        {"detail": f"unknown exercise ids: [{bobs}]"},
    )


# ---------------------------------------------------------------- reads


async def test_the_list_is_newest_first_filtered_and_keyset(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        first = await _propose(mine, sessionmaker, alice, ids)
        await _ok(await mine.post(f"{PROPOSALS}/{first.proposal}/reject"))
        bobs = await _propose(theirs, sessionmaker, bob, ids)
        other = await _propose(mine, sessionmaker, alice, ids, active=False)
        again = await add_proposal(
            sessionmaker,
            alice.id,
            first.program,
            _changes(ids),
            _reasons(ids),
            review_date=date(2026, 12, 20),
        )
        # Only the program of the last one moves on.
        edited = {**_body(ids), "weeks": 10}
        await _ok(await mine.put(f"{PROGRAMS}/{first.program}", json=edited))

        async def page(**params: Any) -> tuple[list[int], int | None]:
            answer = await _ok(await mine.get(PROPOSALS, params=params))
            return [item["id"] for item in answer["items"]], answer["next_before"]

        everything = [again, other.proposal, first.proposal]
        assert everything == sorted(everything, reverse=True)
        assert await page() == (everything, None)
        assert await page(limit=3) == (everything, None)
        assert await page(limit=2) == (everything[:2], other.proposal)
        assert await page(limit=2, before=other.proposal) == ([first.proposal], None)
        assert await page(status="pending") == ([again, other.proposal], None)
        assert await page(status="rejected") == ([first.proposal], None)
        assert await page(status="expired") == ([], None)
        assert await page(program_id=first.program) == ([again, first.proposal], None)
        assert await page(program_id=first.program, status="rejected") == ([first.proposal], None)
        assert await page(program_id=bobs.program) == ([], None)
        listed = (await _ok(await mine.get(PROPOSALS)))["items"]
        assert [item["stale"] for item in listed] == [True, False, False]
        for item in listed:
            assert await _ok(await mine.get(f"{PROPOSALS}/{item['id']}")) == item
        theirs_listed = (await _ok(await theirs.get(PROPOSALS)))["items"]
        assert [item["id"] for item in theirs_listed] == [bobs.proposal]


async def test_a_proposal_reads_as_stored_with_every_exercise_it_names(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    ids: dict[str, int],
) -> None:
    """The changes name four exercises and the swapped-in one; the goal of the second proposal's
    reason is on an exercise that no change names (contract check, B7)."""
    switch = {
        "rule": "template_switch",
        "atomic": False,
        "goal_id": 8,
        "exercise_id": ids["back-squat"],
    }
    changes = [sets_change(ids["bench-press"], 5, 4)]
    async with signed_in(app, alice) as mine:
        proposed = await _propose(mine, sessionmaker, alice, ids)
        answer = await _ok(await mine.get(f"{PROPOSALS}/{proposed.proposal}"))
        second = await _propose(mine, sessionmaker, alice, ids, changes, [switch], active=False)
        named = (await _ok(await mine.get(f"{PROPOSALS}/{second.proposal}")))["exercises"]

    as_stored = [{k: c[k] for k in ("change", "reason", "minor")} for c in answer["changes"]]
    assert as_stored == _changes(ids)
    given = [
        {k: v for k, v in reason.items() if v is not None} for reason in answer["reasons"]
    ]  # a number a rule did not have is null
    assert given == _reasons(ids)
    assert {
        "kind": "program",
        "source": "rules",
        "program_id": proposed.program,
        "base_version": 1,
        "review_date": SUNDAY.isoformat(),
        "status": "pending",
        "decided_at": None,
        "applied_version": None,
        "note": None,
    }.items() <= answer.items()
    assert [e["id"] for e in answer["exercises"]] == sorted(ids.values())
    assert {e["slug"] for e in named} == {"bench-press", "back-squat"}


# ---------------------------------------------------------------- what an approval sets off


async def test_an_engine_version_is_reverted_by_p9_4(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    """Phase 9: every change is revertible, also one an approval made."""
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        proposed = await _propose(mine, sessionmaker, alice, ids)
        bobs = await _propose(theirs, sessionmaker, bob, ids)
        before = await _state(theirs, bobs)
        approved = await _ok(await mine.post(f"{PROPOSALS}/{proposed.proposal}/approve", json={}))
        revert = f"{PROGRAMS}/{proposed.program}/revert"
        await _ok(await mine.post(revert, json={"version": approved["base_version"]}))
        _, versions, after = await _state(mine, proposed)
        params = {"from": 1, "to": 3}
        back = await _ok(await mine.get(f"{PROGRAMS}/{proposed.program}/diff", params=params))
        assert await _state(theirs, bobs) == before
    assert [
        (v["version"], v["change_source"], v["restored_version"]) for v in versions["items"]
    ] == [(3, "user", 1), (2, "engine", None), (1, "user", None)]
    assert back["changes"] == []
    assert after == approved  # what was decided stays as it was


Act = Callable[[httpx.AsyncClient, Proposed], Awaitable[httpx.Response]]


async def _approve(api: httpx.AsyncClient, of: Proposed) -> httpx.Response:
    return await api.post(f"{PROPOSALS}/{of.proposal}/approve", json={})


async def _approve_unknown(api: httpx.AsyncClient, of: Proposed) -> httpx.Response:
    return await api.post(f"{PROPOSALS}/{of.proposal}/approve", json={"changes": [7]})


async def _reject(api: httpx.AsyncClient, of: Proposed) -> httpx.Response:
    return await api.post(f"{PROPOSALS}/{of.proposal}/reject")


@pytest.mark.parametrize(
    ("act", "active", "hevy", "status", "pushes"),
    [
        pytest.param(_approve, True, True, 200, 1, id="an approval"),
        pytest.param(_approve, False, True, 200, 0, id="of an inactive program"),
        pytest.param(_approve, True, False, 200, 0, id="with Hevy off"),
        pytest.param(_approve_unknown, True, True, 422, 0, id="a refused approval"),
        pytest.param(_reject, True, True, 200, 0, id="a rejection"),
    ],
)
async def test_approving_the_active_program_queues_the_push(
    act: Act,
    active: bool,
    hevy: bool,
    status: int,
    pushes: int,
    integration_settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    """P9.17: a new version of the active program is what the user's Hevy routines carry."""
    async for app in _app(integration_settings.model_copy(update={"hevy_enabled": hevy})):
        async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
            await _propose(theirs, sessionmaker, bob, ids)
            proposed = await _propose(mine, sessionmaker, alice, ids, active=active)
            queue: ArqJobQueue = app.state.job_queue
            await queue.pool.flushdb()  # what the two activations queued
            answer = await act(mine, proposed)
        assert answer.status_code == status, answer.text
        push = ("hevy_push_routines", (alice.id,), f"hevy-push:{alice.id}")
        assert await queued(app) == [push] * pushes


async def test_a_deleted_program_takes_its_proposals(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        gone = await _propose(mine, sessionmaker, alice, ids)
        kept = await _propose(mine, sessionmaker, alice, ids, active=False)
        bobs = await _propose(theirs, sessionmaker, bob, ids)
        assert (await mine.delete(f"{PROGRAMS}/{gone.program}")).status_code == 204
        listed = (await _ok(await mine.get(PROPOSALS)))["items"]
        assert [item["id"] for item in listed] == [kept.proposal]
        assert (await mine.get(f"{PROPOSALS}/{gone.proposal}")).status_code == 404
        assert (await theirs.get(f"{PROPOSALS}/{bobs.proposal}")).status_code == 200


async def test_each_decision_and_each_refusal_is_one_line(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    ids: dict[str, int],
) -> None:
    """Ids and counts only: no weight, no payload and never the user's note."""
    async with signed_in(app, alice) as mine:
        approved = await _propose(mine, sessionmaker, alice, ids)
        rejected = await _propose(mine, sessionmaker, alice, ids, active=False)
        with capture_logs() as logs:
            url = f"{PROPOSALS}/{approved.proposal}/approve"
            assert (await mine.post(url, json={"changes": [9]})).status_code == 422
            assert (await mine.post(url, json={"changes": [3, 6]})).status_code == 200
            assert (await mine.post(url, json={})).status_code == 409
            url = f"{PROPOSALS}/{rejected.proposal}/reject"
            assert (await mine.post(url, json={"note": "my knee"})).status_code == 200
            assert (await mine.post(url)).status_code == 409
    first = {"log_level": "info", "user_id": alice.id, "proposal_id": approved.proposal}
    second = {**first, "proposal_id": rejected.proposal}
    decided = {"event": "proposal_decided"}
    refused = {"event": "proposal_refused"}
    assert [line for line in logs if line["event"].startswith("proposal_")] == [
        {**refused, **first, "status": 422, "outcome": "unknown_change"},
        {**decided, **first, "outcome": "approved", "changes": 2, "version": 2},
        {**refused, **first, "status": 409, "outcome": "proposal_decided"},
        {**decided, **second, "outcome": "rejected", "changes": 0, "version": None},
        {**refused, **second, "status": 409, "outcome": "proposal_decided"},
    ]


# ---------------------------------------------------------------- the repository, and two at once


async def test_every_statement_is_the_user_s_own(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    bob: Account,
    ids: dict[str, int],
) -> None:
    """Below the routes, whose first read already answers 404: Bob's repositories find and lock
    nothing of Alice's, and a row he adds is his."""
    async with signed_in(app, alice) as mine, signed_in(app, bob) as theirs:
        proposed = await _propose(mine, sessionmaker, alice, ids)
        bobs = await _propose(theirs, sessionmaker, bob, ids)
    async with sessionmaker.begin() as session:
        repo = ProposalRepository(session, bob.id)
        assert await repo.get(proposed.proposal) is None
        assert await repo.locked(proposed.proposal) is None
        assert await ProgramRepository(session, bob.id).locked(proposed.program) is None
        rows, _ = await repo.page(10)
        assert [(row.id, row.user_id) for row in rows] == [(bobs.proposal, bob.id)]
        own = await repo.locked(bobs.proposal)
        assert own is not None


async def _until_waiting(engine: AsyncEngine, tasks: list[asyncio.Task[httpx.Response]]) -> None:
    """Until every task waits for a lock that the test's own open transaction holds. It waits for
    a condition; the bound only makes a hang fail."""
    waiting = text(
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE wait_event_type = 'Lock' AND datname = current_database()"
    )
    for _ in range(1000):
        async with engine.connect() as connection:
            if await connection.scalar(waiting) == len(tasks) or any(t.done() for t in tasks):
                break
        await asyncio.sleep(0.01)
    assert not any(t.done() for t in tasks)


async def test_two_approvals_at_once_apply_once(
    app: FastAPI,
    engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    ids: dict[str, int],
) -> None:
    """Both have read the proposal as pending and wait for the program row, which the test holds:
    the second reads it again under its locks and finds it decided (a button pressed twice)."""
    async with signed_in(app, alice) as mine:
        proposed = await _propose(mine, sessionmaker, alice, ids)
        tasks: list[asyncio.Task[httpx.Response]] = []
        try:
            async with sessionmaker.begin() as session:
                await session.execute(
                    select(Program.id).where(Program.id == proposed.program).with_for_update()
                )
                tasks += [asyncio.create_task(_approve(mine, proposed)) for _ in range(2)]
                await _until_waiting(engine, tasks)
        finally:  # after the transaction above has ended, so neither waits for it any more
            answers = await asyncio.gather(*tasks)
        versions = await _ok(await mine.get(f"{PROGRAMS}/{proposed.program}/versions"))
    assert sorted(a.status_code for a in answers) == [200, 409]
    (refused,) = [a for a in answers if a.status_code == 409]
    assert refused.json() == {"detail": "proposal_decided"}
    assert [v["version"] for v in versions["items"]] == [2, 1]


async def test_an_approval_beside_the_program_s_deletion_finds_nothing(
    app: FastAPI,
    engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
    alice: Account,
    ids: dict[str, int],
) -> None:
    """It read the proposal before the deletion that takes both committed."""
    async with signed_in(app, alice) as mine:
        proposed = await _propose(mine, sessionmaker, alice, ids)
        tasks: list[asyncio.Task[httpx.Response]] = []
        try:
            async with sessionmaker.begin() as session:
                assert await ProgramRepository(session, alice.id).delete(proposed.program)
                tasks.append(asyncio.create_task(_approve(mine, proposed)))
                await _until_waiting(engine, tasks)
        finally:
            (answer,) = await asyncio.gather(*tasks)
    assert (answer.status_code, answer.json()) == (404, {"detail": "proposal not found"})
