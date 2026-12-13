"""P9.14 spec item 3: one Hevy workout event applied in one transaction (ADR 0040, "Raw plus
projection", "Workout import, in detail"). The raw copy, the workout and exactly its projected
sets; the same event twice writes nothing; an older event is ignored; a delete removes all three;
each user's rows are their own; the connection is locked before the workout (A7); nothing is
queued or sent (R6)."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from prometheus_client import REGISTRY
from redis.asyncio import Redis
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.support.accounts import Account
from tests.support.hevy import NOW
from tests.support.hevy_connections import KEY_1, KEY_2, connect_hevy
from tests.support.hevy_links import builtin_id, link_template, links_of
from tests.support.hevy_workouts import hevy_set, hevy_workout_with, rows_of
from trainsync.core.crypto import TokenCipher
from trainsync.integrations.hevy.models import Workout
from trainsync.modules.hevy.apply import (
    Applied,
    AppliedEvent,
    NewWorkout,
    apply_deleted,
    apply_updated,
)
from trainsync.modules.hevy.models import HevyStatus, LinkOrigin
from trainsync.modules.hevy.projection import imported_workout, workout_client_id
from trainsync.modules.hevy.workout_repository import HevyWorkoutRepository
from trainsync.modules.notifications.models import Notification
from trainsync.modules.stats.models import UserDataVersion
from trainsync.modules.training.client_ids import client_id
from trainsync.modules.training.repository import WorkoutRepository

BENCH = "79D0BB3A"  # in the committed map: the built-in bench press
RUN = "AC1BB830"  # cardio: untracked, and a distance type
ASSISTED = "2C37EC5E"  # pending, weight x reps
PLANK = "C6C9B8A0"  # pending, a duration type
W1 = "0d3c2b1a-0000-4000-8000-0000000000a1"
LATER = NOW + timedelta(days=1)


def _at(minute: int) -> datetime:
    return datetime(2026, 11, 2, 17, 0, tzinfo=UTC) + timedelta(minutes=minute)


def _first_version(updated_at: str = "2026-11-02T18:01:00Z", title: str = "Push") -> Workout:
    """Bench: a warm-up and two working sets; then a run, which is not stored."""
    return Workout.model_validate(
        hevy_workout_with(
            W1,
            [
                (
                    BENCH,
                    [
                        hevy_set(0, kind="warmup", weight_kg=40, reps=10),
                        hevy_set(1, weight_kg=60, reps=8),
                        hevy_set(2, weight_kg=62.5, reps=6),
                    ],
                ),
                (RUN, [hevy_set(0, weight_kg=None, reps=None, duration_seconds=600)]),
            ],
            title=title,
            updated_at=updated_at,
        )
    )


def _edited(updated_at: str = "2026-11-03T08:00:00Z") -> Workout:
    """The first version edited at Hevy: the last bench set gone, the second one heavier."""
    return Workout.model_validate(
        hevy_workout_with(
            W1,
            [
                (
                    BENCH,
                    [
                        hevy_set(0, kind="warmup", weight_kg=40, reps=10),
                        hevy_set(1, weight_kg=65, reps=8),
                    ],
                ),
                (RUN, [hevy_set(0, weight_kg=None, reps=None, duration_seconds=600)]),
            ],
            updated_at=updated_at,
        )
    )


async def _connected(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    account: Account,
    key: str = KEY_1,
    status: HevyStatus = HevyStatus.ACTIVE,
) -> int:
    """The account connected, with links for the bench (built-in) and the run (untracked);
    returns the bench's exercise id."""
    await connect_hevy(
        sessionmaker, cipher, account.id, hevy_user_id=f"hevy-{account.id}", key=key, status=status
    )
    bench = await builtin_id(sessionmaker, "bench-press")
    await link_template(
        sessionmaker, account.id, BENCH, origin=LinkOrigin.BUILTIN, exercise_id=bench
    )
    await link_template(
        sessionmaker,
        account.id,
        RUN,
        origin=LinkOrigin.UNTRACKED,
        title="Running",
        hevy_type="distance_duration",
        primary="cardio",
    )
    return bench


def _set_id(exercise: int, position: int) -> uuid.UUID:
    return client_id(f"hevy:{W1}:{exercise}:{position}")


async def _sets(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int
) -> dict[uuid.UUID, tuple[object, ...]]:
    """The user's sets by client id: exercise, index, reps, weight, warm-up, time."""
    rows = (await rows_of(sessionmaker, user_id))["workout_sets"]
    return {
        row["client_id"]: (
            row["exercise_id"],
            row["set_index"],
            row["reps"],
            row["weight_kg"],
            row["is_warmup"],
            row["completed_at"],
        )
        for row in rows
    }


async def _version(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> int:
    async with sessionmaker() as session:
        found = await session.scalar(
            select(UserDataVersion.version).where(UserDataVersion.user_id == user_id)
        )
    return int(found or 0)


# ---------------------------------------------------------------- an updated event


async def test_a_new_workout_is_written_with_its_sets_and_its_raw_copy(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    bench = await _connected(sessionmaker, cipher, alice)
    workout = _first_version()

    applied = await apply_updated(sessionmaker, alice.id, workout, NOW)

    rows = await rows_of(sessionmaker, alice.id)
    (row,) = rows["workouts"]
    assert applied == Applied(AppliedEvent.UPDATED, inserted=NewWorkout(row["id"], row["ended_at"]))
    assert (
        row["client_id"],
        row["source"],
        row["started_at"],
        row["ended_at"],
        row["notes"],
        row["program_day_id"],
    ) == (workout_client_id(W1), "hevy", _at(0), _at(60), "Push", None)
    assert await _sets(sessionmaker, alice.id) == {
        _set_id(0, 0): (bench, 0, 10, Decimal("40.00"), True, _at(15)),
        _set_id(0, 1): (bench, 1, 8, Decimal("60.00"), False, _at(30)),
        _set_id(0, 2): (bench, 2, 6, Decimal("62.50"), False, _at(45)),
    }
    (raw,) = rows["hevy_workouts"]
    assert raw == {
        "user_id": alice.id,
        "hevy_workout_id": W1,
        "workout_id": row["id"],
        "raw": workout.raw(),
        "hevy_updated_at": workout.updated_at,
        "projected_sets": 3,
        "skipped": {"not_projected_type": 1},
        "synced_at": NOW,
    }


async def test_the_same_workout_twice_writes_nothing(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    await _connected(sessionmaker, cipher, alice)
    assert (await apply_updated(sessionmaker, alice.id, _first_version(), NOW)).event == "updated"
    rows = await rows_of(sessionmaker, alice.id)
    version = await _version(sessionmaker, alice.id)

    again = await apply_updated(sessionmaker, alice.id, _first_version(), LATER)

    assert again == Applied(AppliedEvent.UNCHANGED)
    assert await rows_of(sessionmaker, alice.id) == rows  # `synced_at` included
    assert await _version(sessionmaker, alice.id) == version  # no trigger fired


async def test_an_edit_leaves_exactly_the_new_sets(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    bench = await _connected(sessionmaker, cipher, alice)
    await apply_updated(sessionmaker, alice.id, _first_version(), NOW)

    applied = await apply_updated(sessionmaker, alice.id, _edited(), LATER)

    assert applied.event is AppliedEvent.UPDATED
    # Three slots now: the run keeps the last one.
    assert await _sets(sessionmaker, alice.id) == {
        _set_id(0, 0): (bench, 0, 10, Decimal("40.00"), True, _at(20)),
        _set_id(0, 1): (bench, 1, 8, Decimal("65.00"), False, _at(40)),
    }
    (raw,) = (await rows_of(sessionmaker, alice.id))["hevy_workouts"]
    assert (raw["raw"], raw["projected_sets"], raw["synced_at"]) == (_edited().raw(), 2, LATER)


async def test_an_older_event_changes_nothing(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    await _connected(sessionmaker, cipher, alice)
    await apply_updated(sessionmaker, alice.id, _edited(), NOW)
    rows = await rows_of(sessionmaker, alice.id)

    applied = await apply_updated(sessionmaker, alice.id, _first_version(), LATER)

    assert applied == Applied(AppliedEvent.STALE)
    assert await rows_of(sessionmaker, alice.id) == rows


async def test_a_workout_with_only_skipped_sets_keeps_its_row_without_sets(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    """A cardio session: its `workouts` row and raw copy, no set (A11)."""
    await _connected(sessionmaker, cipher, alice)
    run = Workout.model_validate(
        hevy_workout_with(
            W1, [(RUN, [hevy_set(0, weight_kg=None, reps=None, duration_seconds=1800)] * 2)]
        )
    )

    assert (await apply_updated(sessionmaker, alice.id, run, NOW)).event is AppliedEvent.UPDATED

    rows = await rows_of(sessionmaker, alice.id)
    assert [(w["client_id"], w["source"]) for w in rows["workouts"]] == [
        (workout_client_id(W1), "hevy")
    ]
    assert rows["workout_sets"] == []
    (raw,) = rows["hevy_workouts"]
    assert (raw["projected_sets"], raw["skipped"]) == (0, {"not_projected_type": 2})


async def test_only_templates_with_a_set_to_store_get_their_exercise(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    """`resolve` runs for the `pending` templates `to_resolve` names (A27): the duration
    template stays `pending`, and no exercise is made for it."""
    await _connected(sessionmaker, cipher, alice)
    for template_id, hevy_type, title, primary in (
        (ASSISTED, "bodyweight_assisted", "Pull Up (Assisted)", "lats"),
        (PLANK, "duration", "Plank", "abdominals"),
    ):
        await link_template(
            sessionmaker,
            alice.id,
            template_id,
            origin=LinkOrigin.PENDING,
            title=title,
            hevy_type=hevy_type,
            primary=primary,
            equipment="machine",
        )
    workout = Workout.model_validate(
        hevy_workout_with(
            W1,
            [
                (ASSISTED, [hevy_set(0, weight_kg=20, reps=8)]),
                (PLANK, [hevy_set(0, weight_kg=None, reps=None, duration_seconds=60)]),
            ],
        )
    )

    await apply_updated(sessionmaker, alice.id, workout, NOW)

    links = await links_of(sessionmaker, alice.id)
    assert links[PLANK]["origin"] == "pending"
    assert links[PLANK]["exercise_id"] is None
    made = links[ASSISTED]["exercise_id"]
    assert links[ASSISTED]["origin"] == "created"
    assert list((await _sets(sessionmaker, alice.id)).values()) == [
        (made, 0, 8, Decimal("0.00"), False, _at(30))
    ]
    (raw,) = (await rows_of(sessionmaker, alice.id))["hevy_workouts"]
    assert raw["skipped"] == {"not_projected_type": 1}


async def test_nothing_is_written_once_the_connection_is_being_removed(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    await _connected(sessionmaker, cipher, alice, status=HevyStatus.DISCONNECTING)

    assert await apply_updated(sessionmaker, alice.id, _first_version(), NOW) == Applied(None)
    assert await apply_deleted(sessionmaker, alice.id, W1, None) == Applied(None)

    assert await rows_of(sessionmaker, alice.id) == {
        "workouts": [],
        "workout_sets": [],
        "hevy_workouts": [],
    }


async def test_sets_without_a_link_are_named_for_the_template_sync(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    """The apply queues nothing itself: it names the templates, and the events path queues the
    template sync (A19)."""
    await _connected(sessionmaker, cipher, alice)
    workout = Workout.model_validate(
        hevy_workout_with(W1, [(BENCH, [hevy_set(0)]), ("T-NEW", [hevy_set(0), hevy_set(1)])])
    )

    applied = await apply_updated(sessionmaker, alice.id, workout, NOW)

    (raw,) = (await rows_of(sessionmaker, alice.id))["hevy_workouts"]
    inserted = NewWorkout(raw["workout_id"], datetime(2026, 11, 2, 18, 0, tzinfo=UTC))
    assert applied == Applied(AppliedEvent.UPDATED, frozenset({"T-NEW"}), inserted)
    assert raw["skipped"] == {"no_link": 2}


async def test_the_apply_names_the_workout_it_inserted(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    """P9.15 (R5): the webhook and the incremental sync queue a summary for a workout the apply
    inserted, so the apply names its `workouts` row and its end. The same workout again, an edit
    and an older copy insert nothing; bob's apply of one Hevy id inserts his own row."""
    await _connected(sessionmaker, cipher, alice)
    await _connected(sessionmaker, cipher, bob, KEY_2)
    first = await apply_updated(sessionmaker, alice.id, _first_version(), NOW)
    (row,) = (await rows_of(sessionmaker, alice.id))["workouts"]
    # The end, not the start (17:00): the summary's age counts from it.
    assert first.inserted == NewWorkout(row["id"], datetime(2026, 11, 2, 18, 0, tzinfo=UTC))
    assert row["ended_at"] == datetime(2026, 11, 2, 18, 0, tzinfo=UTC)
    again = (_first_version(), _edited(), _first_version(updated_at="2026-11-01T00:00:00Z"))
    answers = [await apply_updated(sessionmaker, alice.id, w, LATER) for w in again]
    assert [(a.event, a.inserted) for a in answers] == [
        (AppliedEvent.UNCHANGED, None),
        (AppliedEvent.UPDATED, None),
        (AppliedEvent.STALE, None),
    ]
    bob_s = await apply_updated(sessionmaker, bob.id, _first_version(), NOW)
    (bob_row,) = (await rows_of(sessionmaker, bob.id))["workouts"]
    assert bob_row["id"] != row["id"]
    assert bob_s.inserted == NewWorkout(bob_row["id"], datetime(2026, 11, 2, 18, 0, tzinfo=UTC))


# ---------------------------------------------------------------- a deleted event


async def test_a_deleted_event_removes_the_workout_its_sets_and_its_raw_copy(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    await _connected(sessionmaker, cipher, alice)
    await apply_updated(sessionmaker, alice.id, _first_version(), NOW)
    links = await links_of(sessionmaker, alice.id)

    applied = await apply_deleted(sessionmaker, alice.id, W1, _at(24 * 60))

    assert applied == Applied(AppliedEvent.DELETED)
    assert await rows_of(sessionmaker, alice.id) == {
        "workouts": [],
        "workout_sets": [],
        "hevy_workouts": [],
    }
    assert await links_of(sessionmaker, alice.id) == links


async def test_a_deleted_event_for_a_workout_never_seen_changes_nothing(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    await _connected(sessionmaker, cipher, alice)
    await apply_updated(sessionmaker, alice.id, _first_version(), NOW)
    rows = await rows_of(sessionmaker, alice.id)

    applied = await apply_deleted(sessionmaker, alice.id, "never-seen", None)

    assert applied == Applied(AppliedEvent.UNCHANGED)
    assert await rows_of(sessionmaker, alice.id) == rows


async def test_a_delete_older_than_the_stored_copy_changes_nothing(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    await _connected(sessionmaker, cipher, alice)
    await apply_updated(sessionmaker, alice.id, _edited(), NOW)  # updated at 2026-11-03 08:00
    rows = await rows_of(sessionmaker, alice.id)

    applied = await apply_deleted(sessionmaker, alice.id, W1, _at(60))

    assert applied == Applied(AppliedEvent.STALE)
    assert await rows_of(sessionmaker, alice.id) == rows


# ---------------------------------------------------------------- each user's own rows


async def test_each_user_s_apply_writes_only_their_own_rows(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    """One Hevy id in both accounts, so one client id: alice's copy is newer than bob's."""
    await _connected(sessionmaker, cipher, alice, KEY_1)
    await _connected(sessionmaker, cipher, bob, KEY_2)
    await apply_updated(sessionmaker, alice.id, _edited(), NOW)
    alice_rows = await rows_of(sessionmaker, alice.id)

    bob_copy = _first_version(title="Bob's push")
    assert (await apply_updated(sessionmaker, bob.id, bob_copy, NOW)).event == "updated"

    assert await rows_of(sessionmaker, alice.id) == alice_rows
    bob_rows = await rows_of(sessionmaker, bob.id)
    assert [w["notes"] for w in bob_rows["workouts"]] == ["Bob's push"]
    assert [r["raw"] for r in bob_rows["hevy_workouts"]] == [bob_copy.raw()]
    assert len(bob_rows["workout_sets"]) == 3
    bob_workout = bob_rows["workouts"][0]["id"]
    assert {s["workout_id"] for s in bob_rows["workout_sets"]} == {bob_workout}

    # And a delete of that id at bob's removes only bob's.
    assert await apply_deleted(sessionmaker, bob.id, W1, None) == Applied(AppliedEvent.DELETED)
    assert await rows_of(sessionmaker, alice.id) == alice_rows
    assert (await rows_of(sessionmaker, bob.id))["workouts"] == []


async def test_the_repositories_hold_and_read_only_the_caller_s_rows(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
    bob: Account,
) -> None:
    """ADR 0035, given another user's ids: `lock_imported`, `lock`, `stored` and `raw_of`."""
    await _connected(sessionmaker, cipher, alice, KEY_1)
    await _connected(sessionmaker, cipher, bob, KEY_2)
    await apply_updated(sessionmaker, alice.id, _first_version(), NOW)
    alice_workout = (await rows_of(sessionmaker, alice.id))["workouts"][0]["id"]

    async with sessionmaker.begin() as session:
        workouts = WorkoutRepository(session, bob.id)
        raws = HevyWorkoutRepository(session, bob.id)
        assert await workouts.lock(alice_workout) is None
        assert await raws.stored(W1) is None
        assert await raws.raw_of(W1) is None
        held, inserted = await workouts.lock_imported(imported_workout(_first_version()))
        assert (held.user_id, inserted) == (bob.id, True)
        assert held.id != alice_workout


# ---------------------------------------------------------------- order of locks (A7)


@contextmanager
def _statements(engine: AsyncEngine) -> Iterator[list[str]]:
    seen: list[str] = []

    def record(*args: Any) -> None:
        seen.append(args[2])  # (connection, cursor, statement, parameters, context, many)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


def _first(seen: list[str], *parts: str) -> int:
    return next(i for i, statement in enumerate(seen) if all(p in statement for p in parts))


async def test_the_connection_is_locked_before_the_workout(
    engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    alice: Account,
) -> None:
    """A7 and A39: the connection (`FOR NO KEY UPDATE`) first, the `workouts` row second, and the
    stored copy read while both are held: an updated and a deleted event alike."""
    await _connected(sessionmaker, cipher, alice)
    with _statements(engine) as seen:
        await apply_updated(sessionmaker, alice.id, _first_version(), NOW)
    connection = _first(seen, "FROM hevy_connections", "FOR NO KEY UPDATE")
    assert connection < _first(seen, "INSERT INTO workouts")
    assert connection < _first(seen, "FROM workouts", "FOR UPDATE")
    assert _first(seen, "FROM workouts", "FOR UPDATE") < _first(seen, "FROM hevy_workouts")

    with _statements(engine) as seen:
        await apply_deleted(sessionmaker, alice.id, W1, None)
    connection = _first(seen, "FROM hevy_connections", "FOR NO KEY UPDATE")
    held = _first(seen, "FROM workouts", "FOR UPDATE")
    assert connection < held < _first(seen, "DELETE FROM workouts")
    stored = [i for i, s in enumerate(seen) if "FROM hevy_workouts" in s]
    assert stored[-1] > held  # read again while the row is held


# ---------------------------------------------------------------- no news, and the metrics


async def test_an_old_history_queues_no_job_and_sends_no_message(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    redis: Redis,
    alice: Account,
) -> None:
    """R6: the import writes through the repositories; no coach job, no message."""
    await _connected(sessionmaker, cipher, alice)
    for day in range(5):
        workout = Workout.model_validate(
            hevy_workout_with(
                f"0d3c2b1a-0000-4000-8000-00000000000{day}",
                [(BENCH, [hevy_set(0), hevy_set(1)])],
                updated_at=f"2026-10-0{day + 1}T18:01:00Z",
            )
        )
        assert (await apply_updated(sessionmaker, alice.id, workout, NOW)).event == "updated"
    await apply_deleted(sessionmaker, alice.id, "0d3c2b1a-0000-4000-8000-000000000000", None)

    assert await redis.keys("arq:*") == []
    async with sessionmaker() as session:
        assert await session.scalar(select(func.count()).select_from(Notification)) == 0


def _applied(event_name: str) -> float:
    return REGISTRY.get_sample_value("hevy_workouts_applied_total", {"event": event_name}) or 0.0


def _skipped(reason: str) -> float:
    return REGISTRY.get_sample_value("hevy_sets_skipped_total", {"reason": reason}) or 0.0


async def test_the_metrics(
    sessionmaker: async_sessionmaker[AsyncSession], cipher: TokenCipher, alice: Account
) -> None:
    """Each apply counts what it did; skipped sets count for every projection written."""
    await _connected(sessionmaker, cipher, alice)
    events = ("updated", "unchanged", "stale", "deleted")
    before = {name: _applied(name) for name in events}
    skipped = _skipped("not_projected_type")

    await apply_updated(sessionmaker, alice.id, _first_version(), NOW)
    await apply_updated(sessionmaker, alice.id, _first_version(), NOW)
    await apply_updated(sessionmaker, alice.id, _edited(), NOW)
    await apply_updated(sessionmaker, alice.id, _first_version(), NOW)
    await apply_deleted(sessionmaker, alice.id, W1, None)
    await apply_deleted(sessionmaker, alice.id, W1, None)

    assert {name: _applied(name) - before[name] for name in events} == {
        "updated": 2,
        "unchanged": 2,
        "stale": 1,
        "deleted": 1,
    }
    assert _skipped("not_projected_type") - skipped == 2  # the two writes
