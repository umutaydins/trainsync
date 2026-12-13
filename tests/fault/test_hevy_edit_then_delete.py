"""Failure mode: a workout edited and then deleted at Hevy between two syncs (P9.14 spec item 10;
ADR 0040, "Workout import, in detail"). It ends deleted: no row of it is left in `workouts`,
`workout_sets` or `hevy_workouts`, and every other row stays as it was.

What this test can show, and what it cannot (P9.14 QA finding 6): fake_hevy keeps one event per
workout, its latest, as a feed that drops the older events of a workout would, so the sync after
the two changes reads the delete only (`events == 1`). The test proves that a delete read after
an edit removes the workout, its sets and its raw copy and no other row. It does not prove the
order in which the events of one read are applied: it stays green when they are applied newest
first. That order (oldest first, so an edit and a later delete end deleted) is proven by
`test_an_edit_and_a_delete_in_one_read_end_deleted` in
tests/integration/modules/hevy/test_hevy_sync.py, which builds both events itself. fake_hevy and
the jobs share one fake clock; the jobs are called as the worker calls them."""

from datetime import timedelta
from typing import Any

import httpx
import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fake_hevy.state import FakeHevyState
from fake_strava.clock import FakeClock
from tests.support.accounts import create_user
from tests.support.hevy import fake_backed_client
from tests.support.hevy_connections import KEY_1, connect_hevy
from tests.support.hevy_links import job_ctx
from tests.support.hevy_workouts import rows_of
from trainsync.core.crypto import TokenCipher
from trainsync.core.settings import Settings
from trainsync.modules.hevy.tasks import hevy_backfill, hevy_sync, hevy_sync_templates

Rows = dict[str, list[dict[str, object]]]


def _without(rows: Rows, hevy_workout_id: str) -> Rows:
    """The rows of every other Hevy workout."""
    (workout_id,) = [
        r["workout_id"] for r in rows["hevy_workouts"] if r["hevy_workout_id"] == hevy_workout_id
    ]
    return {
        "workouts": [r for r in rows["workouts"] if r["id"] != workout_id],
        "workout_sets": [r for r in rows["workout_sets"] if r["workout_id"] != workout_id],
        "hevy_workouts": [r for r in rows["hevy_workouts"] if r["workout_id"] != workout_id],
    }


async def test_a_workout_edited_and_deleted_between_two_syncs_ends_deleted(
    sessionmaker: async_sessionmaker[AsyncSession],
    cipher: TokenCipher,
    hevy_settings: Settings,
    fake_hevy: FakeHevyState,
    fake_hevy_client: httpx.AsyncClient,
    fake_clock: FakeClock,
) -> None:
    alice = await create_user(sessionmaker, "alice@example.com")
    account = fake_hevy.account_number(1)
    await connect_hevy(sessionmaker, cipher, alice.id, hevy_user_id=account.id, key=KEY_1)
    hevy = fake_backed_client(fake_hevy_client, hevy_settings, clock=fake_clock.now)

    def ctx(job: str) -> dict[str, Any]:
        return job_ctx(sessionmaker, cipher, hevy, f"{job}:{alice.id}", clock=fake_clock.now)

    assert await hevy_sync_templates(ctx("hevy-templates"), alice.id) == "synced"
    assert await hevy_backfill(ctx("hevy-backfill"), alice.id) == "finished"
    fake_clock.advance(timedelta(minutes=15))
    assert await hevy_sync(ctx("hevy-sync"), alice.id) == "synced"  # the first of the two
    before = await rows_of(sessionmaker, alice.id)
    target = next(iter(account.workouts))
    assert target in {r["hevy_workout_id"] for r in before["hevy_workouts"]}

    # In the Hevy app, between the two syncs: the workout renamed, then deleted.
    for change in (
        {"action": "edit", "id": target, "title": "Edited at Hevy"},
        {"action": "delete", "id": target},
    ):
        fake_clock.advance(timedelta(minutes=1))
        answer = await fake_hevy_client.post("/_control/workouts", json=change)
        assert answer.status_code == 200, answer.text

    fake_clock.advance(timedelta(minutes=13))
    with structlog.testing.capture_logs() as entries:
        assert await hevy_sync(ctx("hevy-sync"), alice.id) == "synced"  # the second

    after = await rows_of(sessionmaker, alice.id)
    assert target not in {r["hevy_workout_id"] for r in after["hevy_workouts"]}
    assert after == _without(before, target)
    (line,) = [e for e in entries if e["event"] == "hevy_synced"]
    assert (line["events"], line["deleted"], line["updated"]) == (1, 1, 0)
