"""P9.13, fourth criterion: a re-link changes only that user's link and queues one re-projection;
another user's link for the same template id is untouched. Also the list, its state filter and
pages, the counts in `GET /v1/me/hevy`, `template_for` (spec item 5) and `resolve` (A4)."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import pytest
import structlog
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_hevy.state import FakeHevyState
from tests.support.accounts import Account, create_user, signed_in
from tests.support.hevy import NOW, ManualClock
from tests.support.hevy_connections import KEY_1, KEY_2, connect_hevy, queued
from tests.support.hevy_links import (
    builtin_id,
    exercises_of,
    job_ctx,
    link_template,
    links_of,
    own_exercise,
)
from trainsync.core.crypto import TokenCipher
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.integrations.hevy.client import HevyClient
from trainsync.modules.hevy.dependencies import get_hevy_client
from trainsync.modules.hevy.link_repository import HevyExerciseLinkRepository
from trainsync.modules.hevy.models import HevyExerciseLink, LinkOrigin
from trainsync.modules.hevy.tasks import hevy_sync_templates
from trainsync.modules.training.repository import ExerciseRepository

BENCH_TEMPLATE = "79D0BB3A"
PATH = "/v1/me/hevy/exercises"


def _stamp(at: Any) -> str:
    return str(at.strftime("%Y%m%dT%H%M%S%fZ"))


@dataclass(frozen=True)
class Linked:
    bench: int
    squat: int
    alice_own: int
    bob_own: int


async def _both_linked(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> Linked:
    """alice and bob connected, each with a `builtin` link of the bench template."""
    bench = await builtin_id(sessionmaker, "bench-press")
    for user, key, hevy_user in ((alice, KEY_1, "hevy-of-alice"), (bob, KEY_2, "hevy-of-bob")):
        await connect_hevy(sessionmaker, cipher, user.id, hevy_user_id=hevy_user, key=key)
        await link_template(
            sessionmaker, user.id, BENCH_TEMPLATE, origin=LinkOrigin.BUILTIN, exercise_id=bench
        )
    return Linked(
        bench=bench,
        squat=await builtin_id(sessionmaker, "back-squat"),
        alice_own=await own_exercise(sessionmaker, alice.id, "alice-press", "Alice press"),
        bob_own=await own_exercise(sessionmaker, bob.id, "bob-press", "Bob press"),
    )


# ---------------------------------------------------------------- re-linking


async def test_a_relink_changes_only_that_user_s_link_and_queues_one_reprojection(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    ids = await _both_linked(sessionmaker, cipher, alice, bob)
    app.state.clock = lambda: NOW
    bob_before = await links_of(sessionmaker, bob.id)
    async with signed_in(app, alice) as api:
        response = await api.put(f"{PATH}/{BENCH_TEMPLATE}", json={"exercise_id": ids.alice_own})
    assert response.status_code == 200, response.text
    assert response.json() == {
        "hevy_template_id": BENCH_TEMPLATE,
        "hevy_title": "Bench Press (Barbell)",
        "hevy_type": "weight_reps",
        "origin": "manual",
        "exercise_id": ids.alice_own,
        "exercise_name": "Alice press",
        "updated_at": "2026-10-17T12:07:00Z",
    }
    mine = (await links_of(sessionmaker, alice.id))[BENCH_TEMPLATE]
    assert (mine["origin"], mine["exercise_id"], mine["updated_at"]) == (
        "manual",
        ids.alice_own,
        NOW,
    )
    assert await links_of(sessionmaker, bob.id) == bob_before
    assert await queued(app) == [
        (
            "hevy_reproject",
            (alice.id, BENCH_TEMPLATE),
            f"hevy-reproject:{alice.id}:{BENCH_TEMPLATE}:{_stamp(NOW)}",
        )
    ]


async def test_two_relinks_queue_two_reprojections(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    """R6: a second change while the first re-projection is still queued or running."""
    ids = await _both_linked(sessionmaker, cipher, alice, bob)
    clock = ManualClock()
    app.state.clock = clock
    async with signed_in(app, alice) as api:
        first = await api.put(f"{PATH}/{BENCH_TEMPLATE}", json={"exercise_id": ids.alice_own})
        clock.advance(timedelta(milliseconds=5))
        second = await api.put(f"{PATH}/{BENCH_TEMPLATE}", json={"exercise_id": None})
    assert (first.status_code, second.status_code) == (200, 200)
    jobs = sorted(job[2] for job in await queued(app))
    assert jobs == [
        f"hevy-reproject:{alice.id}:{BENCH_TEMPLATE}:{_stamp(NOW)}",
        f"hevy-reproject:{alice.id}:{BENCH_TEMPLATE}:{_stamp(clock.now)}",
    ]


@pytest.mark.parametrize("whose", ["bob's exercise", "missing id"])
async def test_an_exercise_the_user_cannot_see_is_400(
    whose: str,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    ids = await _both_linked(sessionmaker, cipher, alice, bob)
    before = await links_of(sessionmaker, alice.id)
    exercise_id = ids.bob_own if whose == "bob's exercise" else ids.bob_own + 1000
    async with signed_in(app, alice) as api:
        response = await api.put(f"{PATH}/{BENCH_TEMPLATE}", json={"exercise_id": exercise_id})
    assert (response.status_code, response.json()) == (400, {"detail": "exercise_not_found"})
    assert await links_of(sessionmaker, alice.id) == before
    assert await queued(app) == []


@pytest.mark.parametrize("choice", ["built-in", "null"])
async def test_a_built_in_exercise_and_null_are_accepted(
    choice: str,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    ids = await _both_linked(sessionmaker, cipher, alice, bob)
    exercise_id = ids.squat if choice == "built-in" else None
    async with signed_in(app, alice) as api:
        response = await api.put(f"{PATH}/{BENCH_TEMPLATE}", json={"exercise_id": exercise_id})
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["origin"], body["exercise_id"]) == ("manual", exercise_id)
    assert body["exercise_name"] == ("Back Squat" if exercise_id else None)
    mine = (await links_of(sessionmaker, alice.id))[BENCH_TEMPLATE]
    assert (mine["origin"], mine["exercise_id"]) == ("manual", exercise_id)


def _request_examples(spec: dict[str, Any], path: str, method: str) -> list[object]:
    """Every request example the API document shows for the route, at the body and its model."""
    content = spec["paths"][path][method]["requestBody"]["content"]["application/json"]
    examples: list[object] = [e["value"] for e in content.get("examples", {}).values()]
    if "example" in content:
        examples.append(content["example"])
    ref = content["schema"].get("$ref", "")
    if ref:
        examples += spec["components"]["schemas"][ref.rsplit("/", 1)[-1]].get("examples", [])
    return examples


async def test_the_documented_request_examples_are_accepted(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    """P9.13 QA finding 1: an example the document shows is a body the route takes."""
    await _both_linked(sessionmaker, cipher, alice, bob)
    examples = _request_examples(app.openapi(), f"{PATH}/{{template_id}}", "put")
    assert examples
    async with signed_in(app, alice) as api:
        answers = [
            (example, (await api.put(f"{PATH}/{BENCH_TEMPLATE}", json=example)).status_code)
            for example in examples
        ]
    assert answers == [(example, 200) for example in examples]


@pytest.mark.parametrize(
    ("case", "status", "detail"),
    [
        ("unknown template", 404, "hevy_link_not_found"),
        ("not connected", 404, "hevy_not_connected"),
        ("disconnecting", 409, "hevy_disconnecting"),
    ],
)
async def test_refusals(
    case: str,
    status: int,
    detail: str,
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    ids = await _both_linked(sessionmaker, cipher, alice, bob)
    caller, template = alice, BENCH_TEMPLATE
    if case == "unknown template":
        template = "0000AAAA"
    elif case == "not connected":
        caller = await create_user(sessionmaker, "carol@example.com")
    else:
        async with signed_in(app, alice) as api:
            assert (await api.delete("/v1/me/hevy")).status_code == 202
        await app.state.job_queue.pool.flushdb()  # the disconnect job is not the point here
    before = {u.id: await links_of(sessionmaker, u.id) for u in (alice, bob)}
    async with signed_in(app, caller) as api:
        response = await api.put(f"{PATH}/{template}", json={"exercise_id": ids.squat})
    assert (response.status_code, response.json()) == (status, {"detail": detail})
    assert {u.id: await links_of(sessionmaker, u.id) for u in (alice, bob)} == before
    assert await queued(app) == []


# ---------------------------------------------------------------- the list and the counts


LINKS_OF_EACH_ORIGIN = {
    "00000001": LinkOrigin.BUILTIN,
    "00000002": LinkOrigin.CREATED,
    "00000003": LinkOrigin.UNTRACKED,
    "00000004": LinkOrigin.PENDING,
    "00000005": LinkOrigin.MANUAL,  # "not tracked"
    "00000006": LinkOrigin.MANUAL,  # with an exercise
}


async def _one_of_each(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, user: Account
) -> None:
    await connect_hevy(sessionmaker, cipher, user.id, hevy_user_id=f"h-{user.id}", key="k")
    bench = await builtin_id(sessionmaker, "bench-press")
    own = await own_exercise(sessionmaker, user.id, f"own-{user.id}", "Own")
    exercises = {"00000001": bench, "00000002": own, "00000006": bench}
    for template_id, origin in LINKS_OF_EACH_ORIGIN.items():
        await link_template(
            sessionmaker,
            user.id,
            template_id,
            origin=origin,
            exercise_id=exercises.get(template_id),
        )


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("all", list(LINKS_OF_EACH_ORIGIN)),
        ("created", ["00000002"]),
        ("untracked", ["00000003", "00000005"]),
        ("pending", ["00000004"]),
    ],
)
async def test_the_state_filter(
    state: str,
    expected: list[str],
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    await _one_of_each(sessionmaker, cipher, alice)
    async with signed_in(app, alice) as api:
        response = await api.get(PATH, params={"state": state})
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["hevy_template_id"] for item in body["items"]] == expected
    assert body["next_cursor"] is None


async def test_pages_follow_the_cursor(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    await connect_hevy(sessionmaker, cipher, alice.id, hevy_user_id="h", key="k")
    template_ids = [f"T{n:07d}" for n in range(12)]
    for template_id in reversed(template_ids):
        await link_template(sessionmaker, alice.id, template_id, origin=LinkOrigin.PENDING)
    pages: list[list[str]] = []
    cursor: str | None = None
    async with signed_in(app, alice) as api:
        while True:
            params = {"limit": 5} | ({"cursor": cursor} if cursor else {})
            body = (await api.get(PATH, params=params)).json()
            pages.append([item["hevy_template_id"] for item in body["items"]])
            cursor = body["next_cursor"]
            if cursor is None:
                break
    assert [len(page) for page in pages] == [5, 5, 2]
    assert [t for page in pages for t in page] == template_ids


async def test_lists_and_counts_never_show_another_user_s_links(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    """F6: `GET /v1/me/hevy/exercises` has no path parameter, so the isolation walk misses it."""
    await connect_hevy(sessionmaker, cipher, alice.id, hevy_user_id="h-a", key="ka")
    await link_template(sessionmaker, alice.id, "0000000A", origin=LinkOrigin.PENDING)
    await link_template(sessionmaker, alice.id, "0000000B", origin=LinkOrigin.UNTRACKED)
    await _one_of_each(sessionmaker, cipher, bob)
    async with signed_in(app, alice) as as_alice, signed_in(app, bob) as as_bob:
        alice_list = (await as_alice.get(PATH)).json()["items"]
        bob_list = (await as_bob.get(PATH)).json()["items"]
        alice_counts = (await as_alice.get("/v1/me/hevy")).json()["exercise_links"]
        bob_counts = (await as_bob.get("/v1/me/hevy")).json()["exercise_links"]
    assert [i["hevy_template_id"] for i in alice_list] == ["0000000A", "0000000B"]
    assert [i["hevy_template_id"] for i in bob_list] == list(LINKS_OF_EACH_ORIGIN)
    assert alice_counts == {"total": 2, "created": 0, "untracked": 1, "pending": 1}
    assert bob_counts == {"total": 6, "created": 1, "untracked": 2, "pending": 1}


async def test_hevy_off_answers_404_on_the_new_routes(
    integration_settings: Settings,
    hevy_client: HevyClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    ids = await _both_linked(sessionmaker, cipher, alice, bob)
    before = await links_of(sessionmaker, alice.id)
    app = create_app(integration_settings)
    app.dependency_overrides[get_hevy_client] = lambda: hevy_client
    async with LifespanManager(app), signed_in(app, alice) as api:
        answers = [
            await api.get(PATH),
            await api.put(f"{PATH}/{BENCH_TEMPLATE}", json={"exercise_id": ids.squat}),
        ]
        jobs = await queued(app)
    for answer in answers:
        assert (answer.status_code, answer.json()) == (404, {"detail": "Not Found"})
    assert await links_of(sessionmaker, alice.id) == before
    assert jobs == []


# ---------------------------------------------------------------- template_for (spec item 5)


Setup = Callable[[async_sessionmaker[AsyncSession], int, int, Linked], Awaitable[None]]


async def _manual_beats_builtin(sm: Any, alice_id: int, bob_id: int, ids: Linked) -> None:
    # Its id sorts after the built-in template's: the origin decides, not the order of ids.
    await link_template(sm, alice_id, "ZZZZ0001", origin=LinkOrigin.MANUAL, exercise_id=ids.bench)


async def _builtin_beats_created(sm: Any, alice_id: int, bob_id: int, ids: Linked) -> None:
    await link_template(sm, alice_id, "00000001", origin=LinkOrigin.CREATED, exercise_id=ids.bench)


async def _created(sm: Any, alice_id: int, bob_id: int, ids: Linked) -> None:
    await link_template(
        sm, alice_id, "00000002", origin=LinkOrigin.CREATED, exercise_id=ids.alice_own
    )


async def _no_link(sm: Any, alice_id: int, bob_id: int, ids: Linked) -> None:
    await _drop_bench_link(sm, alice_id)


async def _not_built_in(sm: Any, alice_id: int, bob_id: int, ids: Linked) -> None:
    """alice's own exercise with the slug of a built-in in the map: not the built-in."""
    await _drop_bench_link(sm, alice_id)


async def _relinked_elsewhere(sm: Any, alice_id: int, bob_id: int, ids: Linked) -> None:
    await _drop_bench_link(sm, alice_id)
    await link_template(
        sm, alice_id, BENCH_TEMPLATE, origin=LinkOrigin.MANUAL, exercise_id=ids.squat
    )


async def _another_user_s_link(sm: Any, alice_id: int, bob_id: int, ids: Linked) -> None:
    await _drop_bench_link(sm, alice_id)
    await link_template(sm, bob_id, "00000001", origin=LinkOrigin.MANUAL, exercise_id=ids.bench)


async def _drop_bench_link(sm: async_sessionmaker[AsyncSession], user_id: int) -> None:
    async with sm.begin() as session:
        await session.execute(
            delete(HevyExerciseLink).where(
                HevyExerciseLink.user_id == user_id,
                HevyExerciseLink.hevy_template_id == BENCH_TEMPLATE,
            )
        )


TEMPLATE_FOR: dict[str, tuple[Setup, str, str | None]] = {
    # (setup, which exercise is asked for, the answer)
    "manual beats builtin": (_manual_beats_builtin, "bench", "ZZZZ0001"),
    "builtin beats created": (_builtin_beats_created, "bench", BENCH_TEMPLATE),
    "created": (_created, "alice_own", "00000002"),
    "no link: the map": (_no_link, "bench", BENCH_TEMPLATE),
    "no link, not in the map: none": (_not_built_in, "alice_bench", None),
    "the map's template re-linked elsewhere: none": (_relinked_elsewhere, "bench", None),
    "another user's link does not count": (_another_user_s_link, "bench", BENCH_TEMPLATE),
}


@pytest.mark.parametrize("case", TEMPLATE_FOR)
async def test_template_for(
    case: str,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    ids = await _both_linked(sessionmaker, cipher, alice, bob)
    alice_bench = await own_exercise(sessionmaker, alice.id, "bench-press", "My bench")
    setup, asked, expected = TEMPLATE_FOR[case]
    await setup(sessionmaker, alice.id, bob.id, ids)
    exercise_id = {
        "bench": ids.bench,
        "alice_own": ids.alice_own,
        "alice_bench": alice_bench,
    }[asked]
    async with sessionmaker() as session:
        found = await HevyExerciseLinkRepository(session, alice.id).template_for(exercise_id)
    assert found == expected


# ---------------------------------------------------------------- resolve (A4, for P9.14)


PULL_UP_ASSISTED = "2C37EC5E"


async def _pending_and_others(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> Linked:
    ids = await _both_linked(sessionmaker, cipher, alice, bob)
    for user in (alice, bob):
        await link_template(
            sessionmaker,
            user.id,
            PULL_UP_ASSISTED,
            origin=LinkOrigin.PENDING,
            title="Pull Up (Assisted)",
            hevy_type="bodyweight_assisted_reps",
            primary="lats",
            secondary=["biceps", "upper_back"],
            equipment="machine",
        )
    await link_template(sessionmaker, alice.id, "00000005", origin=LinkOrigin.MANUAL)
    await link_template(sessionmaker, alice.id, "00000003", origin=LinkOrigin.UNTRACKED)
    return ids


async def test_resolve_creates_a_pending_exercise_once(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    ids = await _pending_and_others(sessionmaker, cipher, alice, bob)
    bob_links = await links_of(sessionmaker, bob.id)
    bob_exercises = await exercises_of(sessionmaker, bob.id)
    asked = [PULL_UP_ASSISTED, "00000005", "00000003", BENCH_TEMPLATE, "0000AAAA"]

    answers = []
    for at in (NOW, NOW + timedelta(minutes=1)):
        async with sessionmaker.begin() as session:
            answers.append(await HevyExerciseLinkRepository(session, alice.id).resolve(asked, at))

    first, second = answers
    made = first[PULL_UP_ASSISTED]
    assert isinstance(made, int)
    assert (
        first
        == second
        == {
            PULL_UP_ASSISTED: made,
            "00000005": None,
            "00000003": None,
            BENCH_TEMPLATE: ids.bench,
        }
    )
    link = (await links_of(sessionmaker, alice.id))[PULL_UP_ASSISTED]
    assert (link["origin"], link["exercise_id"], link["updated_at"]) == ("created", made, NOW)
    pull_up = [e for e in await exercises_of(sessionmaker, alice.id) if e["id"] == made]
    assert pull_up == [
        {
            "id": made,
            "slug": "hevy-2c37ec5e",
            "name": "Pull Up (Assisted)",
            "primary_muscle": "back",
            "secondary_muscles": ["biceps"],
            "equipment": "machine",
            "movement_pattern": None,
            "is_custom": True,
        }
    ]
    assert await links_of(sessionmaker, bob.id) == bob_links
    assert await exercises_of(sessionmaker, bob.id) == bob_exercises


async def test_resolve_keeps_a_choice_made_meanwhile(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A `PUT` that commits while `resolve` makes the exercise wins: the link stays `manual`."""
    ids = await _pending_and_others(sessionmaker, cipher, alice, bob)
    original = ExerciseRepository.ensure_custom

    async def user_chooses_first(self: ExerciseRepository, *args: Any, **kwargs: Any) -> int:
        async with sessionmaker.begin() as other:
            await HevyExerciseLinkRepository(other, alice.id).relink(
                PULL_UP_ASSISTED, ids.squat, NOW
            )
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(ExerciseRepository, "ensure_custom", user_chooses_first)
    async with sessionmaker.begin() as session:
        answer = await HevyExerciseLinkRepository(session, alice.id).resolve(
            [PULL_UP_ASSISTED], NOW
        )
    assert answer == {PULL_UP_ASSISTED: ids.squat}
    link = (await links_of(sessionmaker, alice.id))[PULL_UP_ASSISTED]
    assert (link["origin"], link["exercise_id"]) == ("manual", ids.squat)


# ---------------------------------------------------------------- log lines


async def test_no_log_line_holds_a_template_title(
    app: FastAPI,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_client: HevyClient,
    alice: Account,
    fake_hevy: FakeHevyState,
) -> None:
    await connect_hevy(
        sessionmaker, cipher, alice.id, hevy_user_id=fake_hevy.account_number(1).id, key=KEY_1
    )
    titles = [t.title for t in fake_hevy.templates(fake_hevy.account_number(1))]
    squat = await builtin_id(sessionmaker, "back-squat")
    ctx = job_ctx(sessionmaker, cipher, hevy_client, f"hevy-templates:{alice.id}")
    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync_templates(ctx, alice.id) == "synced"
        async with signed_in(app, alice) as api:
            response = await api.put(f"{PATH}/900001", json={"exercise_id": squat})
            assert response.status_code == 200, response.text
            refused = await api.put(f"{PATH}/900001", json={"exercise_id": squat + 100_000})
            assert refused.status_code == 400
        async with sessionmaker.begin() as session:
            await HevyExerciseLinkRepository(session, alice.id).resolve(["2C37EC5E"], NOW)
    for entry in entries:
        assert not any(title in repr(entry) for title in titles), entry

    def line(event: str) -> dict[str, Any]:
        (found,) = [e for e in entries if e["event"] == event]
        assert found["log_level"] == "info"
        return found

    relinked = line("hevy_exercise_relinked")
    assert {k: relinked[k] for k in relinked if k not in ("event", "log_level")} == {
        "user_id": alice.id,
        "hevy_template_id": "900001",
        "exercise_id": squat,
        "reproject_enqueued": True,
    }
    refused_line = line("hevy_exercise_relink_refused")
    assert (refused_line["user_id"], refused_line["status"], refused_line["outcome"]) == (
        alice.id,
        400,
        "exercise_not_found",
    )
    created = line("hevy_exercise_created")
    assert (created["user_id"], created["hevy_template_id"]) == (alice.id, "2C37EC5E")
    assert isinstance(created["exercise_id"], int)
