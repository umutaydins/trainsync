"""P9.7, ADR 0047: the weekly review of a program beside the drafts of a language model. The rules
go first: a review writes the same with and without a draft, and the draft that waits gives way. To
the rules an approved draft is what an edit by hand is.

Two users who trained alike, in Los Angeles: Alice has drafts, Bob has none. The job runs at ten
past midnight there, on Monday, and reviews Sunday 13 December 2026. No draft is ever `applied`:
every test here ends with that look at the whole table.
"""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from asgi_lifespan import LifespanManager
from pydantic import SecretStr
from sqlalchemy import func, select, update
from structlog.testing import capture_logs

from tests.support.accounts import Account, signed_in
from tests.support.hevy_links import NoQueue
from tests.support.lifters import (
    BENCH,
    SQUAT,
    WRITTEN,
    Lifter,
    Sessions,
    add_lifter,
    add_rows,
    content_of,
    date_versions,
    train,
)
from tests.support.llm import FakeAnthropic, drafts
from tests.support.proposals import SUNDAY, add_proposal, draft_reason
from tests.support.reviews import ID, ex, program
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.integrations.anthropic.structured import LanguageModel
from trainsync.modules.proposals.approval import approve
from trainsync.modules.proposals.changes import stored_changes
from trainsync.modules.proposals.models import Proposal, ProposalSource, ProposalStatus
from trainsync.modules.proposals.tasks import (
    PROPOSALS_CTX_KEY,
    ProposalDeps,
    review_nutrition,
    review_program,
)
from trainsync.modules.training.models import ChangeSource, ProgramGoal
from trainsync.modules.training.program_diff import ExerciseSwapped
from trainsync.modules.training.program_snapshot import ProgramSnapshot
from trainsync.modules.training.repository import ProgramRepository
from trainsync.modules.users.models import UserSettings

NOW = datetime(2026, 12, 14, 8, 10, tzinfo=UTC)
LOS_ANGELES = ZoneInfo("America/Los_Angeles")
WEDNESDAY, MONDAY = date(2026, 12, 9), date(2026, 12, 14)
PRESS, INCLINE = ID["overhead-press"], ID["incline-bench-press"]
# A rest of 120 s for the squat's 90: alone, the kind of change a review may make without asking.
REST = {
    "type": "rest_changed",
    "day_index": 0,
    "position": 0,
    "exercise_id": SQUAT,
    "before": 90,
    "after": 120,
}


@pytest.fixture(autouse=True)
async def no_draft_is_applied(clean_state: None, sessionmaker: Sessions) -> AsyncIterator[None]:
    yield
    async with sessionmaker() as session:
        applied = await session.scalar(
            select(func.count())
            .select_from(Proposal)
            .where(Proposal.source == ProposalSource.LLM, Proposal.status == ProposalStatus.APPLIED)
        )
    assert applied == 0


async def _two(
    sessionmaker: Sessions, content: ProgramSnapshot | None = None
) -> tuple[Lifter, Lifter]:
    alice, bob = [
        await add_lifter(sessionmaker, f"{name}@example.com", LOS_ANGELES, content=content)
        for name in ("alice", "bob")
    ]
    return alice, bob


def _ctx(
    sessionmaker: Sessions, settings: Settings, *, auto_apply: bool = False, feature: bool = True
) -> dict[str, Any]:
    """The worker's ctx on a deployment where the feature is on, or off and without a key."""
    fields = {
        "auto_apply_minor": auto_apply,
        "anthropic_api_key": SecretStr("sk-test" if feature else ""),
        "proposals_llm_enabled": feature,
    }
    settings = settings.model_copy(update=fields)
    deps = ProposalDeps(sessionmaker, settings, lambda: NOW, NoQueue())
    return {PROPOSALS_CTX_KEY: deps}


def _evening(day: int) -> datetime:
    return datetime.combine(date(2026, 12, day), time(19), LOS_ANGELES)


async def _stall(sessionmaker: Sessions, who: Lifter) -> None:
    """Bench press, the second day's 5 x 5: 80 kg three times without a gain."""
    for day, last in ((7, 5), (9, 5), (11, 4)):
        at = _evening(day)
        await train(sessionmaker, who, at, BENCH, 80, 5, 5, 5, 5, last, day_id=who.days[1])


async def _draft(
    sessionmaker: Sessions,
    who: Lifter,
    day: date,
    status: ProposalStatus = ProposalStatus.PENDING,
) -> int:
    """A draft of that day with the squat's longer rest alone."""
    made = await add_proposal(
        sessionmaker,
        who.id,
        who.program,
        [{"change": REST, "reason": 0, "minor": False}],
        [draft_reason(SQUAT)],
        review_date=day,
        source=ProposalSource.LLM,
    )
    if status is not ProposalStatus.PENDING:
        went_in = status is ProposalStatus.APPROVED
        async with sessionmaker.begin() as session:
            await session.execute(
                update(Proposal)
                .where(Proposal.id == made)
                .values(
                    status=status.value,
                    decided_at=NOW - timedelta(hours=5),
                    applied_version=2 if went_in else None,
                    applied_changes=[0] if went_in else None,
                )
            )
    return made


async def _of(sessionmaker: Sessions, who: Lifter, source: ProposalSource) -> list[Proposal]:
    async with sessionmaker() as session:
        rows = await session.scalars(
            select(Proposal)
            .where(Proposal.user_id == who.id, Proposal.source == source.value)
            .order_by(Proposal.id)
        )
        return list(rows)


async def _by_rules(sessionmaker: Sessions, who: Lifter) -> list[dict[str, Any]]:
    """Everything the rules wrote, but for the ids of the row, its user and its program."""
    own = {"id", "user_id", "program_id", "created_at"}
    return [
        {c.name: getattr(row, c.name) for c in Proposal.__table__.columns if c.name not in own}
        for row in await _of(sessionmaker, who, ProposalSource.RULES)
    ]


# ---------------------------------------------------------------- the same with and without one


@pytest.mark.parametrize("day", [WEDNESDAY, SUNDAY, MONDAY], ids=["Wednesday", "Sunday", "Monday"])
async def test_a_review_writes_the_same_beside_a_draft_which_gives_way(
    sessionmaker: Sessions, integration_settings: Settings, day: date
) -> None:
    """Bob's deployment has the feature off. A draft of Wednesday expires because it is an older
    week's, one of the Sunday itself or of the minutes after midnight because a rule wrote."""
    alice, bob = await _two(sessionmaker)
    for who in (alice, bob):
        await _stall(sessionmaker, who)
    draft = await _draft(sessionmaker, alice, day)
    on = _ctx(sessionmaker, integration_settings)
    off = _ctx(sessionmaker, integration_settings, feature=False)
    with capture_logs() as logs:
        assert await review_program(on, alice.id, SUNDAY) == "proposed"
        assert await review_program(off, bob.id, SUNDAY) == "proposed"

    [row] = await _of(sessionmaker, alice, ProposalSource.LLM)
    assert (row.id, row.status, row.decided_at) == (draft, "expired", NOW)
    [made] = await _by_rules(sessionmaker, alice)
    assert made["status"] == "pending"
    assert len(made["payload"]) == 3
    assert await _by_rules(sessionmaker, bob) == [made]
    hers, his = [dict(line) for line in logs if line["event"] == "program_review"]
    assert (hers.pop("expired"), his.pop("expired")) == (1, 0)
    for line in (hers, his):
        for own in ("user_id", "program_id", "proposal_id"):
            assert line.pop(own) is not None
    assert hers == his


@pytest.mark.parametrize(
    "status", [ProposalStatus.APPROVED, ProposalStatus.REJECTED, ProposalStatus.EXPIRED]
)
async def test_a_draft_of_the_sunday_is_no_review_of_it(
    sessionmaker: Sessions, integration_settings: Settings, status: ProposalStatus
) -> None:
    alice, bob = await _two(sessionmaker)
    for who in (alice, bob):
        await _stall(sessionmaker, who)
    await _draft(sessionmaker, alice, SUNDAY, status)
    ctx = _ctx(sessionmaker, integration_settings)
    for who in (alice, bob):
        assert await review_program(ctx, who.id, SUNDAY) == "proposed"
    assert await _by_rules(sessionmaker, alice) == await _by_rules(sessionmaker, bob)
    [row] = await _of(sessionmaker, alice, ProposalSource.LLM)
    assert (row.status, row.decided_at) == (status, NOW - timedelta(hours=5))
    assert await review_program(ctx, alice.id, SUNDAY) == "already_reviewed"


async def test_an_approved_draft_is_to_the_rules_what_an_edit_by_hand_is(
    sessionmaker: Sessions, integration_settings: Settings
) -> None:
    """Alice's draft of 2 December put the incline press in the bench press's place, and Bob did so
    himself. It stalls, and cannot go higher than 5-8 in a strength program: the rules propose the
    bench press to both. A swap of the rules' own within three weeks would have ruled it out."""
    plan = program([ex(SQUAT, 3, 5, 8, 60)], [ex(BENCH, 3, 5, 8, 60)], goal=ProgramGoal.STRENGTH)
    swapped = program([ex(SQUAT, 3, 5, 8, 60)], [ex(INCLINE, 3, 5, 8)], goal=ProgramGoal.STRENGTH)
    alice, bob = await _two(sessionmaker, plan)
    change = {
        "type": "exercise_swapped",
        "day_index": 1,
        "position": 0,
        "before": ex(BENCH, 3, 5, 8, 60).model_dump(mode="json"),
        "after": ex(INCLINE, 3, 5, 8).model_dump(mode="json"),
    }
    decided = _evening(2)
    draft = await add_proposal(
        sessionmaker,
        alice.id,
        alice.program,
        [{"change": change, "reason": 0, "minor": False}],
        [draft_reason(BENCH)],
        review_date=decided.date(),
        source=ProposalSource.LLM,
    )
    async with sessionmaker.begin() as session:
        await approve(session, alice.id, draft, None, decided)
        await ProgramRepository(session, bob.id).change(
            bob.program, swapped, source=ChangeSource.USER
        )
    for who in (alice, bob):
        await date_versions(sessionmaker, who.program, WRITTEN, decided)
        assert await content_of(sessionmaker, who) == (2, swapped)
        for day in (7, 9, 11):
            at = _evening(day)
            await train(sessionmaker, who, at, INCLINE, 80, 7, 6, 6, day_id=who.days[1])
    ctx = _ctx(sessionmaker, integration_settings)
    for who in (alice, bob):
        assert await review_program(ctx, who.id, SUNDAY) == "proposed"
    [made] = await _by_rules(sessionmaker, alice)
    [back] = [c.change for c in stored_changes(made["payload"])]
    assert isinstance(back, ExerciseSwapped)
    assert back.after.exercise_id == BENCH
    assert await _by_rules(sessionmaker, bob) == [made]


# ---------------------------------------------------------------- applied, or nothing to say


async def test_a_review_that_only_applies_minor_changes_expires_the_draft_too(
    sessionmaker: Sessions, integration_settings: Settings
) -> None:
    """Overhead press: 100 kg for 12 and more twice, so 105 kg, which the review writes by itself as
    version 2. The draft was made on version 1; its own change, a rest, is not in version 2."""
    plan = program([ex(SQUAT, 3, 5, 8, 80)], [ex(PRESS, 3, 8, 10, 90)])
    alice, bob = await _two(sessionmaker, plan)
    for who in (alice, bob):
        await add_rows(sessionmaker, UserSettings(user_id=who.id, auto_apply_minor=True))
        for day in (8, 10):
            at = _evening(day)
            await train(sessionmaker, who, at, PRESS, 100, 12, 12, 12, day_id=who.days[1])
    await _draft(sessionmaker, alice, SUNDAY)
    ctx = _ctx(sessionmaker, integration_settings)
    for who in (alice, bob):
        assert await review_program(ctx, who.id, SUNDAY) == "applied"
        heavier = program([ex(SQUAT, 3, 5, 8, 80)], [ex(PRESS, 3, 8, 10, 105)])
        assert await content_of(sessionmaker, who) == (2, heavier)
    [row] = await _of(sessionmaker, alice, ProposalSource.LLM)
    assert (row.status, row.decided_at, row.applied_changes) == ("expired", NOW, None)
    assert await _by_rules(sessionmaker, alice) == await _by_rules(sessionmaker, bob)


@pytest.mark.parametrize(
    ("day", "status", "expired"),
    [(SUNDAY, "pending", 0), (MONDAY, "pending", 0), (WEDNESDAY, "expired", 1)],
    ids=["Sunday", "Monday", "Wednesday"],
)
async def test_where_no_rule_fires_a_draft_waits_on_until_the_next_week(
    sessionmaker: Sessions, integration_settings: Settings, day: date, status: str, expired: int
) -> None:
    """Auto-apply is on, and the draft is of a rest alone: it is the user's to approve (F4)."""
    alice, bob = await _two(sessionmaker)
    await _draft(sessionmaker, alice, day)
    other = await _draft(sessionmaker, bob, WEDNESDAY)
    ctx = _ctx(sessionmaker, integration_settings, auto_apply=True)
    with capture_logs() as logs:
        assert await review_program(ctx, alice.id, SUNDAY) == "nothing"
    [row] = await _of(sessionmaker, alice, ProposalSource.LLM)
    assert row.status == status
    assert [line["expired"] for line in logs] == [expired]
    version, _ = await content_of(sessionmaker, alice)
    assert version == 1
    [his] = await _of(sessionmaker, bob, ProposalSource.LLM)
    assert (his.id, his.status) == (other, "pending")


async def test_the_review_of_the_targets_leaves_a_draft_alone(
    sessionmaker: Sessions, integration_settings: Settings
) -> None:
    alice, _ = await _two(sessionmaker)
    await _draft(sessionmaker, alice, WEDNESDAY)
    ctx = _ctx(sessionmaker, integration_settings)
    assert await review_nutrition(ctx, alice.id, SUNDAY) == "no_profile"
    [row] = await _of(sessionmaker, alice, ProposalSource.LLM)
    assert row.status == "pending"


async def test_no_weekly_job_asks_the_model(
    sessionmaker: Sessions, integration_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the feature on (F2): a draft is made because the user asked for it just then."""
    asked = []

    async def ask(*_: object, **__: object) -> None:
        asked.append(1)

    monkeypatch.setattr(LanguageModel, "ask", ask)
    alice, _ = await _two(sessionmaker)
    await _stall(sessionmaker, alice)
    ctx = _ctx(sessionmaker, integration_settings)
    assert await review_program(ctx, alice.id, SUNDAY) == "proposed"
    await review_nutrition(ctx, alice.id, SUNDAY)
    assert asked == []
    assert await _of(sessionmaker, alice, ProposalSource.LLM) == []


# ---------------------------------------------------------------- a review during the call


@pytest.mark.parametrize(
    ("auto_apply", "detail", "statuses"),
    [(False, "proposal_pending", ["pending"]), (True, "program_changed", ["applied"])],
    ids=["that proposes", "that applies"],
)
async def test_a_review_while_the_model_answers_goes_first(
    sessionmaker: Sessions,
    integration_settings: Settings,
    auto_apply: bool,
    detail: str,
    statuses: list[str],
) -> None:
    """Asked a minute before the job runs. The press goes up by 5 %, or is proposed to."""
    plan = program([ex(SQUAT, 3, 5, 8, 80)], [ex(PRESS, 3, 8, 10, 90)])
    alice, _ = await _two(sessionmaker, plan)
    for day in (8, 10):
        at = _evening(day)
        await train(sessionmaker, alice, at, PRESS, 100, 12, 12, 12, day_id=alice.days[1])
    ctx = _ctx(sessionmaker, integration_settings, auto_apply=auto_apply)

    async def meanwhile() -> None:
        await review_program(ctx, alice.id, SUNDAY)

    app = create_app(ctx[PROPOSALS_CTX_KEY].settings)
    app.state.clock = lambda: NOW
    async with LifespanManager(app):
        rest = {"type": "rest", "day": 0, "place": 0, "rest_seconds": 120}
        fake = FakeAnthropic(drafts(rest), meanwhile=meanwhile)
        app.state.llm = fake.model(app.state.settings)
        async with signed_in(app, Account(alice.id, "alice@example.com")) as api:
            answer = await api.post("/v1/proposals/draft", json={"request": "Longer rests"})
    assert (answer.status_code, answer.json()) == (409, {"detail": detail})
    assert await _of(sessionmaker, alice, ProposalSource.LLM) == []
    made = await _of(sessionmaker, alice, ProposalSource.RULES)
    assert [row.status for row in made] == statuses
