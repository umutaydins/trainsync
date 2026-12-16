"""P9.6, ADR 0046: proposals of calorie and protein targets over `/v1/proposals`: approving one,
whole or in part, rejecting one, what makes one stale and the way back.

Two users throughout (ADR 0035), far apart and with other numbers. Each proposal is what the rule
makes of the user's rows (`nutrition/inputs.py`, `nutrition/targets.py`), stored as a review stores
it. The log and the weights never change, so an estimate is what the user eats:

- Alice, in Tokyo: male, born 1991, 180 cm, 80 kg, 2500 kcal a day and a goal of 75 kg. 0.5 % a week
  is 440 kcal a day: 2060. One step from the 2437 she typed is 2290. 1.6 x 80 = 128 g.
- Bob, in Los Angeles: female, born 1996, 168 cm, 61 kg, 2000 kcal a day and a goal of 58 kg in 182
  days. 3 x 7700 / 182 = 126.9 kcal a day: 1873.1. One step from 1400 is 1550, above 75 % of 2000.
  1.6 x 61 = 97.6 g, and no protein target.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from tests.support.accounts import Account, signed_in
from tests.support.eaters import add_eater
from tests.support.hevy_connections import queued
from tests.support.lifters import SQUAT, add_program, add_rows
from tests.support.proposals import (
    SUNDAY,
    add_nutrition_proposal,
    add_proposal,
    sets_change,
    volume_reason,
)
from tests.support.reviews import ex, program
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.nutrition.models import NutritionProfile
from trainsync.modules.proposals.models import Proposal
from trainsync.modules.proposals.nutrition.inputs import read_targets
from trainsync.modules.proposals.nutrition.targets import TargetReview, propose
from trainsync.modules.stats.models import Goal, GoalKind

D = Decimal
WEEK = timedelta(weeks=1)
NOW = datetime(2026, 12, 14, 6, 37, 5, tzinfo=UTC)
TOKYO, LOS_ANGELES = ZoneInfo("Asia/Tokyo"), ZoneInfo("America/Los_Angeles")
ZONES = {"alice@example.com": TOKYO, "bob@example.com": LOS_ANGELES}
PROPOSALS, PROFILE, GOALS = "/v1/proposals", "/v1/nutrition/profile", "/v1/goals"
DAYS = range(-20, 43)  # six weeks before the review of day 22 and three after it

type Sessions = async_sessionmaker[AsyncSession]


@pytest.fixture
async def app(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    # Hevy on: an approval of a program's changes would queue a push of the routines.
    app = create_app(integration_settings.model_copy(update={"hevy_enabled": True}))
    app.state.clock = lambda: NOW
    async with LifespanManager(app):
        yield app


@pytest.fixture
async def alice(sessionmaker: Sessions) -> Account:
    return await add_eater(
        sessionmaker,
        "alice@example.com",
        TOKYO,
        NutritionProfile(
            sex="male",
            birth_year=1991,
            height_cm=D("180.0"),
            activity_baseline="light",
            kcal_target=2437,
            protein_target_g=120,
        ),
        dict.fromkeys(DAYS, 2500),
        dict.fromkeys(DAYS, 80.0),
        Goal(
            kind=GoalKind.WEIGHT.value,
            target=D("75.00"),
            active=True,
            created_at=datetime(2026, 11, 20, tzinfo=UTC),
        ),
    )


@pytest.fixture
async def bob(sessionmaker: Sessions) -> Account:
    return await add_eater(
        sessionmaker,
        "bob@example.com",
        LOS_ANGELES,
        NutritionProfile(
            sex="female",
            birth_year=1996,
            height_cm=D("168.0"),
            activity_baseline="moderate",
            kcal_target=1400,
        ),
        dict.fromkeys(DAYS, 2000),
        dict.fromkeys(DAYS, 61.0),
        Goal(
            kind=GoalKind.WEIGHT.value,
            target=D("58.00"),
            target_date=date(2027, 6, 13),
            active=True,
            created_at=datetime(2026, 11, 20, tzinfo=UTC),
        ),
    )


async def _ok(response: httpx.Response, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


type Asked = list[tuple[int | None, int]]


async def _review(
    sessionmaker: Sessions, who: Account, sunday: date = SUNDAY
) -> tuple[int | None, Asked]:
    """What the rule makes of the user's rows on that Sunday, and for the first one the proposal
    that holds it."""
    async with sessionmaker() as session:
        review = await read_targets(session, who.id, sunday, ZONES[who.email])
    assert isinstance(review, TargetReview)
    targets = propose(review)
    asked = [(target.change.before, target.change.after) for target in targets]
    if sunday != SUNDAY:
        return None, asked
    return await add_nutrition_proposal(sessionmaker, who.id, targets), asked


async def _propose(sessionmaker: Sessions, who: Account) -> str:
    """The path of the user's pending proposal."""
    proposal, _ = await _review(sessionmaker, who)
    return f"{PROPOSALS}/{proposal}"


async def _state(api: httpx.AsyncClient, proposal: str) -> list[dict[str, Any]]:
    """The profile and the proposal, as the user reads them."""
    return [await _ok(await api.get(path)) for path in (PROFILE, proposal)]


async def test_a_proposal_reads_as_it_was_made(
    app: FastAPI, sessionmaker: Sessions, alice: Account, bob: Account
) -> None:
    """The calories before the protein, each with a reason of its own, and none of them minor."""
    for who, made in (
        (alice, [("kcal_target_changed", 2437, 2290), ("protein_target_changed", 120, 130)]),
        (bob, [("kcal_target_changed", 1400, 1550), ("protein_target_changed", None, 100)]),
    ):
        proposal = await _propose(sessionmaker, who)
        async with signed_in(app, who) as api:
            answer = await _ok(await api.get(proposal))
        changes = [(c["index"], c["reason"], c["minor"], c["applied"]) for c in answer["changes"]]
        assert changes == [(0, 0, False, False), (1, 1, False, False)]
        assert [tuple(c["change"].values()) for c in answer["changes"]] == made
        assert [r["rule"] for r in answer["reasons"]] == ["energy_target", "protein_target"]
        assert (answer["kind"], answer["source"]) == ("nutrition", "rules")
        assert (answer["review_date"], answer["stale"]) == ("2026-12-13", False)
        assert (answer["program_id"], answer["base_version"], answer["exercises"]) == (
            None,
            None,
            [],
        )


# ---------------------------------------------------------------- approve and reject


@pytest.mark.parametrize(
    ("body", "applied", "kcal", "protein"),
    [
        pytest.param({}, [0, 1], 2290, 130, id="both"),
        pytest.param({"changes": [1, 0]}, [0, 1], 2290, 130, id="both by their index"),
        pytest.param({"changes": [0]}, [0], 2290, 120, id="the calories alone"),
        pytest.param({"changes": [1]}, [1], 2437, 130, id="the protein alone"),
    ],
)
async def test_an_approval_writes_its_targets_and_nothing_else(
    body: dict[str, Any],
    applied: list[int],
    kcal: int,
    protein: int,
    app: FastAPI,
    sessionmaker: Sessions,
    alice: Account,
    bob: Account,
) -> None:
    mine, bobs = await _propose(sessionmaker, alice), await _propose(sessionmaker, bob)
    async with signed_in(app, alice) as api, signed_in(app, bob) as theirs:
        (profile, pending), before = await _state(api, mine), await _state(theirs, bobs)
        answer = await _ok(await api.post(f"{mine}/approve", json=body))
        after, stored = await _state(api, mine)
        assert await _state(theirs, bobs) == before

    assert (profile["kcal_target"], profile["protein_target_g"]) == (2437, 120)
    assert after == {
        **profile,
        "kcal_target": kcal,
        "protein_target_g": protein,
        "updated_at": "2026-12-14T06:37:05Z",
    }
    assert (pending["status"], pending["stale"]) == ("pending", False)
    assert answer == {
        **pending,
        "status": "approved",
        "decided_at": "2026-12-14T06:37:05Z",
        "changes": [{**c, "applied": c["index"] in applied} for c in pending["changes"]],
    }
    assert answer["applied_version"] is None  # a profile has no versions
    assert stored == answer
    async with sessionmaker() as session:
        row = await session.get(Proposal, answer["id"])
    assert row is not None
    assert row.applied_changes == applied


async def test_a_rejection_changes_no_target(
    app: FastAPI, sessionmaker: Sessions, alice: Account, bob: Account
) -> None:
    mine, bobs = await _propose(sessionmaker, alice), await _propose(sessionmaker, bob)
    async with signed_in(app, alice) as api, signed_in(app, bob) as theirs:
        (profile, pending), before = await _state(api, mine), await _state(theirs, bobs)
        answer = await _ok(await api.post(f"{mine}/reject", json={"note": "Not this week"}))
        assert await _state(api, mine) == [profile, answer]
        assert await _state(theirs, bobs) == before
    assert answer == {
        **pending,
        "status": "rejected",
        "note": "Not this week",
        "decided_at": "2026-12-14T06:37:05Z",
    }


@pytest.mark.parametrize(
    ("who", "decision", "body", "targets", "after_one", "after_two", "after_three"),
    [
        pytest.param("alice", "approve", {}, (2290, 130), [], [], [(2290, 2140)], id="less, a yes"),
        pytest.param(
            "alice",
            "approve",
            {"changes": [0]},
            (2290, 120),
            [],
            [],
            [(2290, 2140), (120, 130)],
            id="less, without the protein",
        ),
        pytest.param(
            "alice",
            "approve",
            {"changes": [1]},
            (2437, 130),
            [],
            [],
            [(2437, 2290)],
            id="less, the protein alone",
        ),
        pytest.param(
            "alice",
            "reject",
            {},
            (2437, 120),
            [],
            [],
            [(2437, 2290), (120, 130)],
            id="less, a no",
        ),
        pytest.param(
            "bob",
            "approve",
            {},
            (1550, 100),
            [(1550, 1700)],
            [(1550, 1700)],
            [(1550, 1700)],
            id="more, a yes",
        ),
        pytest.param(
            "bob",
            "approve",
            {"changes": [0]},
            (1550, None),
            [(1550, 1700)],
            [(1550, 1700)],
            [(1550, 1700), (None, 100)],
            id="more, without the protein",
        ),
        pytest.param(
            "bob",
            "approve",
            {"changes": [1]},
            (1400, 100),
            [],
            [],
            [(1400, 1550)],
            id="more, the protein alone",
        ),
    ],
)
async def test_what_an_approval_left_out_is_a_no_to_the_next_two_reviews(
    who: str,
    decision: str,
    body: dict[str, Any],
    targets: tuple[int | None, int | None],
    after_one: Asked,
    after_two: Asked,
    after_three: Asked,
    app: FastAPI,
    sessionmaker: Sessions,
    alice: Account,
    bob: Account,
) -> None:
    """From the stored rows alone: the same log and weights, one, two and three Sundays later. After
    a yes only a lower target rests, after a no the question does."""
    chosen, other = (alice, bob) if who == "alice" else (bob, alice)
    await _propose(sessionmaker, other)  # whose answer, none, says nothing here
    proposal = await _propose(sessionmaker, chosen)
    async with signed_in(app, chosen) as api:
        await _ok(await api.post(f"{proposal}/{decision}", json=body))
        profile = await _ok(await api.get(PROFILE))
    assert (profile["kcal_target"], profile["protein_target_g"]) == targets
    asked = [(await _review(sessionmaker, chosen, SUNDAY + n * WEEK))[1] for n in (1, 2, 3)]
    assert asked == [after_one, after_two, after_three]


async def test_the_target_before_is_the_way_back(
    app: FastAPI, sessionmaker: Sessions, alice: Account
) -> None:
    """The approved proposal holds the number the user had typed; set again like any target, it
    stays for two reviews (A8)."""
    proposal = await _propose(sessionmaker, alice)
    async with signed_in(app, alice) as api:
        profile = await _ok(await api.get(PROFILE))
        approved = await _ok(await api.post(f"{proposal}/approve", json={"changes": [0]}))
        (kcal, _) = approved["changes"]
        assert (kcal["applied"], kcal["change"]["before"]) == (True, 2437)
        now = await _ok(await api.get(PROFILE))
        assert now["kcal_target"] == kcal["change"]["after"] == 2290
        fields = ("sex", "birth_year", "height_cm", "activity_baseline", "protein_target_g")
        back = {**{name: now[name] for name in fields}, "kcal_target": kcal["change"]["before"]}
        assert await _ok(await api.put(PROFILE, json=back)) == {
            **profile,
            "updated_at": "2026-12-14T06:37:05Z",
        }
        assert await _ok(await api.get(proposal)) == approved  # what was decided stays
    asked = [(await _review(sessionmaker, alice, SUNDAY + n * WEEK))[1] for n in (1, 2, 3)]
    assert asked == [[], [], [(2437, 2290), (120, 130)]]


# ---------------------------------------------------------------- stale

Act = Callable[[httpx.AsyncClient], Awaitable[object]]


def _saved(**changed: Any) -> Act:
    """The profile sent again, with these fields changed."""

    async def act(api: httpx.AsyncClient) -> None:
        profile = await _ok(await api.get(PROFILE))
        fields = ("sex", "birth_year", "height_cm", "activity_baseline")
        targets = ("kcal_target", "protein_target_g")
        kept = {name: profile[name] for name in fields + targets}
        await _ok(await api.put(PROFILE, json={**kept, **changed}))

    return act


def _goal(**changed: Any) -> Act:
    async def act(api: httpx.AsyncClient) -> None:
        goals = (await _ok(await api.get(GOALS, params={"active": True})))["items"]
        (weight,) = [goal for goal in goals if goal["kind"] == "weight"]
        await _ok(await api.patch(f"{GOALS}/{weight['id']}", json=changed))

    return act


async def _another_goal(api: httpx.AsyncClient) -> None:
    await _goal(active=False)(api)
    await _ok(await api.post(GOALS, json={"kind": "weight", "target": 75}), 201)


async def _other_kind_ended(api: httpx.AsyncClient) -> None:
    goals = (await _ok(await api.get(GOALS, params={"active": True})))["items"]
    (fat,) = [goal for goal in goals if goal["kind"] == "body_fat_pct"]
    assert (await api.delete(f"{GOALS}/{fat['id']}")).status_code == 204


async def _weighed(api: httpx.AsyncClient) -> None:
    await _ok(await api.put("/v1/training/body-metrics/2026-12-14", json={"weight_kg": 84}))


@pytest.mark.parametrize(
    "act",
    [
        pytest.param(_saved(kcal_target=2400), id="the calories"),
        pytest.param(_saved(protein_target_g=125), id="the protein"),
        pytest.param(_saved(sex="female"), id="the sex"),
        pytest.param(_saved(birth_year=1990), id="the birth year"),
        pytest.param(_saved(height_cm=181), id="the height"),
        pytest.param(_goal(target=74), id="the goal's target"),
        pytest.param(_goal(target_date="2027-06-13"), id="the goal's date"),
        pytest.param(_goal(active=False), id="the goal ended"),
        pytest.param(_another_goal, id="another goal, the same target"),
    ],
)
async def test_a_stale_proposal_can_only_be_rejected(
    act: Act, app: FastAPI, sessionmaker: Sessions, alice: Account, bob: Account
) -> None:
    mine, bobs = await _propose(sessionmaker, alice), await _propose(sessionmaker, bob)
    async with signed_in(app, alice) as api, signed_in(app, bob) as theirs:
        await act(api)
        before = await _state(api, mine)
        assert (before[1]["status"], before[1]["stale"]) == ("pending", True)
        listed = (await _ok(await api.get(PROPOSALS)))["items"]
        assert [(item["id"], item["stale"]) for item in listed] == [(before[1]["id"], True)]
        # Also for the change whose own numbers still stand.
        for body in ({}, {"changes": [0]}, {"changes": [1]}):
            refused = await api.post(f"{mine}/approve", json=body)
            assert (refused.status_code, refused.json()) == (409, {"detail": "proposal_stale"})
        assert await _state(api, mine) == before
        # Bob's has the same kind of numbers and still stands.
        assert (await _ok(await theirs.post(f"{bobs}/approve", json={})))["status"] == "approved"
        rejected = await _ok(await api.post(f"{mine}/reject"))
        assert (rejected["status"], rejected["stale"]) == ("rejected", False)


@pytest.mark.parametrize(
    "act",
    [
        pytest.param(_saved(), id="the same profile saved again"),
        pytest.param(_saved(activity_baseline="moderate"), id="another activity"),
        pytest.param(_other_kind_ended, id="a goal of another kind ended"),
        pytest.param(_weighed, id="a new weight"),
    ],
)
async def test_what_the_targets_do_not_rest_on_leaves_a_proposal_as_it_was(
    act: Act, app: FastAPI, sessionmaker: Sessions, alice: Account
) -> None:
    proposal = await _propose(sessionmaker, alice)
    async with signed_in(app, alice) as api:
        await act(api)
        assert (await _ok(await api.get(proposal)))["stale"] is False
        assert (await _ok(await api.post(f"{proposal}/approve", json={})))["status"] == "approved"
        assert (await _ok(await api.get(PROFILE)))["kcal_target"] == 2290


@pytest.mark.parametrize(
    ("who", "now", "stale"),
    [
        # Tokyo's Sunday the 20th at 23:59 and its Monday at 00:00: in UTC the 20th both times.
        pytest.param("alice", datetime(2026, 12, 20, 14, 59, tzinfo=UTC), False, id="Tokyo 23:59"),
        pytest.param("alice", datetime(2026, 12, 20, 15, 0, tzinfo=UTC), True, id="Tokyo 00:00"),
        # The same two minutes in Los Angeles: in UTC the 21st both times.
        pytest.param("bob", datetime(2026, 12, 21, 7, 59, tzinfo=UTC), False, id="L.A. 23:59"),
        pytest.param("bob", datetime(2026, 12, 21, 8, 0, tzinfo=UTC), True, id="L.A. 00:00"),
    ],
)
async def test_a_proposal_is_stale_from_the_eighth_day_of_the_user_s(
    who: str,
    now: datetime,
    stale: bool,
    app: FastAPI,
    sessionmaker: Sessions,
    alice: Account,
    bob: Account,
) -> None:
    """Where no review ran to expire it (A38). The answers and the approval go by the same day. A
    program's proposal goes by its program's version alone (ADR 0045)."""
    chosen = alice if who == "alice" else bob
    async with sessionmaker.begin() as session:
        planned, _ = await add_program(session, chosen.id, program([ex(SQUAT, 3, 5, 8)]))
    changes = [sets_change(SQUAT, 3, 4)]
    of_program = await add_proposal(
        sessionmaker, chosen.id, planned, changes, [volume_reason()], review_date=SUNDAY - WEEK
    )
    proposal = await _propose(sessionmaker, chosen)
    app.state.clock = lambda: now
    async with signed_in(app, chosen) as api:
        before = await _state(api, proposal)
        assert (before[1]["status"], before[1]["stale"]) == ("pending", stale)
        listed = (await _ok(await api.get(PROPOSALS)))["items"]
        assert [(item["id"], item["stale"]) for item in listed] == [
            (before[1]["id"], stale),
            (of_program, False),
        ]
        answer = await api.post(f"{proposal}/approve", json={})
        if stale:
            assert (answer.status_code, answer.json()) == (409, {"detail": "proposal_stale"})
            assert await _state(api, proposal) == before
        else:
            assert (await _ok(answer))["status"] == "approved"
        assert (await _ok(await api.post(f"{PROPOSALS}/{of_program}/approve", json={})))[
            "status"
        ] == "approved"


# ---------------------------------------------------------------- refusals


async def test_a_change_the_proposal_does_not_hold_is_refused(
    app: FastAPI, sessionmaker: Sessions, alice: Account
) -> None:
    proposal = await _propose(sessionmaker, alice)
    async with signed_in(app, alice) as api:
        before = await _state(api, proposal)
        refused = await api.post(f"{proposal}/approve", json={"changes": [0, 2]})
        assert (refused.status_code, refused.json()) == (422, {"detail": "unknown_change"})
        assert await _state(api, proposal) == before


async def test_another_user_s_proposal_answers_as_a_missing_one(
    app: FastAPI, sessionmaker: Sessions, alice: Account, bob: Account
) -> None:
    mine, bobs = await _propose(sessionmaker, alice), await _propose(sessionmaker, bob)
    async with signed_in(app, alice) as api, signed_in(app, bob) as theirs:
        before = [await _state(api, mine), await _state(theirs, bobs)]
        for answer in (
            await api.get(bobs),
            await api.post(f"{bobs}/approve", json={}),
            await api.post(f"{bobs}/reject"),
        ):
            assert (answer.status_code, answer.json()) == (404, {"detail": "proposal not found"})
        listed = (await _ok(await api.get(PROPOSALS)))["items"]
        assert [item["id"] for item in listed] == [before[0][1]["id"]]
        assert [await _state(api, mine), await _state(theirs, bobs)] == before


@pytest.mark.parametrize(
    ("first", "second"),
    [("approve", "approve"), ("reject", "approve"), ("approve", "reject")],
)
async def test_a_proposal_is_decided_once(
    first: str, second: str, app: FastAPI, sessionmaker: Sessions, alice: Account
) -> None:
    proposal = await _propose(sessionmaker, alice)
    # The protein alone, so that the second approval has something left to write.
    bodies: dict[str, dict[str, Any]] = {"approve": {"changes": [1]}, "reject": {}}
    async with signed_in(app, alice) as api:
        await _ok(await api.post(f"{proposal}/{first}", json=bodies[first]))
        before = await _state(api, proposal)
        bodies = {"approve": {"changes": [0]}, "reject": {"note": "again"}}
        refused = await api.post(f"{proposal}/{second}", json=bodies[second])
        assert (refused.status_code, refused.json()) == (409, {"detail": "proposal_decided"})
        assert await _state(api, proposal) == before


# ---------------------------------------------------------------- what an approval sets off


async def test_the_statistics_show_the_new_target_at_once(
    app: FastAPI, sessionmaker: Sessions, alice: Account
) -> None:
    """ADR 0038: a long summary comes from the cache until a row it reads changes."""
    proposal = await _propose(sessionmaker, alice)
    async with signed_in(app, alice) as api:

        async def target() -> int:
            answer = await _ok(await api.get("/v1/stats/summary", params={"period": "6m"}))
            found: int = answer["nutrition"]["kcal_target"]
            return found

        assert [await target(), await target()] == [2437, 2437]
        await _ok(await api.post(f"{proposal}/approve", json={"changes": [0]}))
        assert await target() == 2290


async def test_an_approval_of_targets_pushes_no_routine(
    app: FastAPI, sessionmaker: Sessions, alice: Account
) -> None:
    """Alice has an active program, whose next version would queue a push (P9.17)."""
    async with sessionmaker.begin() as session:
        await add_program(session, alice.id, program([ex(SQUAT, 3, 5, 8)]))
    proposal = await _propose(sessionmaker, alice)
    async with signed_in(app, alice) as api:
        await _ok(await api.post(f"{proposal}/approve", json={}))
    assert await queued(app) == []


async def test_each_decision_and_each_refusal_is_one_line(
    app: FastAPI, sessionmaker: Sessions, alice: Account, bob: Account
) -> None:
    """Ids and counts only: no target, no weight and never the user's note."""
    mine, bobs = await _propose(sessionmaker, alice), await _propose(sessionmaker, bob)
    async with signed_in(app, alice) as api, signed_in(app, bob) as theirs:
        ids = [(await _ok(await a.get(p)))["id"] for a, p in ((api, mine), (theirs, bobs))]
        with capture_logs() as logs:
            assert (await api.post(f"{mine}/approve", json={"changes": [7]})).status_code == 422
            assert (await api.post(f"{mine}/approve", json={"changes": [1]})).status_code == 200
            assert (await api.post(f"{mine}/approve", json={})).status_code == 409
            await _goal(target=57)(theirs)
            assert (await theirs.post(f"{bobs}/approve", json={})).status_code == 409
            assert (await theirs.post(f"{bobs}/reject", json={"note": "no"})).status_code == 200
    first = {"log_level": "info", "user_id": alice.id, "proposal_id": ids[0]}
    second = {"log_level": "info", "user_id": bob.id, "proposal_id": ids[1]}
    decided, refused = {"event": "proposal_decided"}, {"event": "proposal_refused"}
    assert [line for line in logs if line["event"].startswith("proposal_")] == [
        {**refused, **first, "status": 422, "outcome": "unknown_change"},
        {**decided, **first, "outcome": "approved", "changes": 1, "version": None},
        {**refused, **first, "status": 409, "outcome": "proposal_decided"},
        {**refused, **second, "status": 409, "outcome": "proposal_stale"},
        {**decided, **second, "outcome": "rejected", "changes": 0, "version": None},
    ]


# ---------------------------------------------------------------- the table (migration 0029, A24)


async def _added(sessionmaker: Sessions, user_id: int, **values: Any) -> str | None:
    """Adds a nutrition proposal that every other check takes; the name of the constraint or the
    index that refused it, None when it was stored."""
    row = Proposal(
        **{
            "user_id": user_id,
            "kind": "nutrition",
            "source": "rules",
            "status": "pending",
            "payload": [{"change": {}}],
            "reasons": [{"rule": "energy_target"}],
            "review_date": SUNDAY,
            **values,
        }
    )
    try:
        await add_rows(sessionmaker, row)
    except IntegrityError as exc:
        return str(getattr(exc.orig and exc.orig.__cause__, "constraint_name", "unnamed"))
    return None


async def test_the_table_refuses_an_applied_nutrition_proposal(
    sessionmaker: Sessions, alice: Account
) -> None:
    """`applied` is what a review wrote without asking. The same row is stored as `approved`."""
    decided = {"decided_at": NOW, "applied_changes": [0]}
    refused = await _added(sessionmaker, alice.id, status="applied", **decided)
    assert refused == "ck_proposals_nutrition_never_applied"
    assert await _added(sessionmaker, alice.id, status="approved", **decided) is None


async def test_the_table_holds_one_pending_nutrition_proposal_a_user(
    sessionmaker: Sessions, alice: Account, bob: Account
) -> None:
    assert await _added(sessionmaker, alice.id) is None
    again = await _added(sessionmaker, alice.id, review_date=SUNDAY + WEEK)
    assert again == "uq_proposals_pending_nutrition"
    assert await _added(sessionmaker, bob.id) is None  # another user's
    # A decided one beside it, and a program's that waits.
    assert await _added(sessionmaker, alice.id, status="expired", decided_at=NOW) is None
    async with sessionmaker.begin() as session:
        planned, _ = await add_program(session, alice.id, program([ex(SQUAT, 3, 5, 8)]))
    of_program = {"kind": "program", "program_id": planned, "base_version": 1}
    assert await _added(sessionmaker, alice.id, **of_program) is None
