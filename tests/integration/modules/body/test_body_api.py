"""P9.1, ADR 0042: `/v1/body`, the caller's measurements and trend weight.

`PUT /v1/body/measurements` is idempotent by the sample key (`201` new, `200` the stored row);
the list is keyset-paged, newest first; a delete answers another user's id as if it did not
exist; the trend is the EMA of plan 3.3 over each local day's weight, with the 7- and 28-day
changes at `to` and the lean masses of plan 3.4. Two users throughout (ADR 0035), in two zones.
Invented users and weights only.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support.accounts import Account, client, create_user, signed_in
from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.body.models import BodyMeasurement
from trainsync.modules.stats.cache import data_version

# 00:30 on 10-30 in Istanbul, still 10-29 in UTC: the trend's default `to` is the user's today.
NOW = datetime(2026, 10, 29, 21, 30, tzinfo=UTC)
MEASUREMENTS = "/v1/body/measurements"
TREND = "/v1/body/trend"


@pytest.fixture
async def app(integration_settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(integration_settings)
    app.state.clock = lambda: NOW
    async with LifespanManager(app):
        yield app


@pytest.fixture
async def alice(sessionmaker: async_sessionmaker[AsyncSession]) -> Account:
    return await create_user(sessionmaker, "alice@example.com", timezone="Europe/Istanbul")


@pytest.fixture
async def bob(sessionmaker: async_sessionmaker[AsyncSession]) -> Account:
    return await create_user(sessionmaker, "bob@example.com", timezone="America/Los_Angeles")


def _m(kind: str, value: float, at: str) -> dict[str, Any]:
    return {"kind": kind, "value": value, "measured_at": at}


async def _put(api: httpx.AsyncClient, body: dict[str, Any], status: int = 201) -> dict[str, Any]:
    response = await api.put(MEASUREMENTS, json=body)
    assert response.status_code == status, response.text
    answer: dict[str, Any] = response.json()
    return answer


async def _get(api: httpx.AsyncClient, path: str, **params: object) -> dict[str, Any]:
    response = await api.get(path, params=params)
    assert response.status_code == 200, response.text
    answer: dict[str, Any] = response.json()
    return answer


async def _keys(
    sessionmaker: async_sessionmaker[AsyncSession], user_id: int
) -> list[tuple[int, str]]:
    async with sessionmaker() as session:
        rows = await session.execute(
            select(BodyMeasurement.id, BodyMeasurement.dedup_key)
            .where(BodyMeasurement.user_id == user_id)
            .order_by(BodyMeasurement.id)
        )
        return [(row_id, key) for row_id, key in rows.all()]


async def _version(sessionmaker: async_sessionmaker[AsyncSession], user_id: int) -> int:
    async with sessionmaker() as session:
        return await data_version(session, user_id)


async def test_the_same_measurement_twice_is_one_row(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account
) -> None:
    body = _m("weight", 78.4, "2026-10-18T07:42:10+03:00")
    async with signed_in(app, alice) as api:
        first = await _put(api, body)
        assert first == {
            "id": first["id"],
            "kind": "weight",
            "value": 78.4,
            "unit": "kg",
            "measured_at": "2026-10-18T04:42:10Z",
            "source": "manual",
            "source_name": None,
            "created_at": first["created_at"],
        }
        version = await _version(sessionmaker, alice.id)
        # The same sample again, also within the same rounded second (half up) and in UTC, and
        # the same value written with a trailing zero: the stored row, 200.
        for at in (
            "2026-10-18T07:42:10+03:00",
            "2026-10-18T07:42:10.400+03:00",
            "2026-10-18T07:42:09.600+03:00",
            "2026-10-18T04:42:10Z",
        ):
            assert await _put(api, _m("weight", 78.4, at), 200) == first, at
        assert await _put(api, {**body, "value": "78.40"}, 200) == first
        assert len(await _keys(sessionmaker, alice.id)) == 1
        assert await _version(sessionmaker, alice.id) == version  # a repeat writes nothing
        # Another second, another value or another kind is another sample.
        other_second = await _put(api, _m("weight", 78.4, "2026-10-18T07:42:10.500+03:00"))
        other_value = await _put(api, _m("weight", 78.5, "2026-10-18T07:42:10+03:00"))
        other_kind = await _put(api, _m("body_fat_pct", 78.4, "2026-10-18T07:42:10+03:00"))
    assert other_second["measured_at"] == "2026-10-18T04:42:11Z"
    assert other_kind["unit"] == "%"
    ids = {first["id"], other_second["id"], other_value["id"], other_kind["id"]}
    assert len(ids) == 4
    assert {row_id for row_id, _ in await _keys(sessionmaker, alice.id)} == ids


async def test_two_users_with_the_same_measurement_have_a_row_each(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    body = _m("weight", 78.4, "2026-10-18T07:42:10+03:00")
    async with signed_in(app, alice) as as_alice, signed_in(app, bob) as as_bob:
        mine = await _put(as_alice, body)
        theirs = await _put(as_bob, body)
        assert theirs["id"] != mine["id"]
        assert await _put(as_bob, body, 200) == theirs  # Bob's repeat reads Bob's row back
        assert await _put(as_alice, body, 200) == mine
        assert (await _get(as_alice, MEASUREMENTS))["items"] == [mine]
        assert (await _get(as_bob, MEASUREMENTS))["items"] == [theirs]
        # The key is per user, not in the hash: one key, two rows.
        [(_, alice_key)] = await _keys(sessionmaker, alice.id)
        assert await _keys(sessionmaker, bob.id) == [(theirs["id"], alice_key)]

        # Bob cannot delete Alice's row, and learns nothing from trying: the answer is the one
        # for an id that does not exist.
        stolen = await as_bob.delete(f"{MEASUREMENTS}/{mine['id']}")
        missing = await as_bob.delete(f"{MEASUREMENTS}/{mine['id'] + theirs['id'] + 1000}")
        assert stolen.status_code == 404
        assert stolen.json() == {"detail": "measurement not found"}
        assert (missing.status_code, missing.json()) == (404, stolen.json())
        assert (await _get(as_alice, MEASUREMENTS))["items"] == [mine]

        deleted = await as_alice.delete(f"{MEASUREMENTS}/{mine['id']}")
        assert (deleted.status_code, deleted.content) == (204, b"")
        assert (await _get(as_alice, MEASUREMENTS))["items"] == []
        assert (await _get(as_bob, MEASUREMENTS))["items"] == [theirs]
        assert (await as_alice.delete(f"{MEASUREMENTS}/{mine['id']}")).status_code == 404


async def _write_the_fixture(alice_api: httpx.AsyncClient, bob_api: httpx.AsyncClient) -> None:
    """Plan 3.3's weights and plan 3.4's lean-mass cases for Alice (Europe/Istanbul, UTC+3)."""
    for body in (
        _m("weight", 80.00, "2026-10-01T07:00:00+03:00"),
        _m("body_fat_pct", 20.0, "2026-10-01T07:05:00+03:00"),  # 300 s: derives
        _m("weight", 85.00, "2026-10-02T06:00:00+03:00"),  # not the day's latest
        _m("weight", 81.00, "2026-10-02T07:00:00+03:00"),
        _m("body_fat_pct", 18.5, "2026-10-02T07:05:01+03:00"),  # 301 s: nothing
        _m("weight", 79.00, "2026-10-04T09:00:00+03:00"),
        _m("body_fat_pct", 20.0, "2026-10-04T09:01:00+03:00"),
        _m("lean_mass_kg", 63.90, "2026-10-04T09:03:00+03:00"),  # measured, 180 s: wins
        _m("weight", 80.10, "2026-10-08T07:57:30+03:00"),  # 150 s before the body fat
        _m("weight", 79.90, "2026-10-08T08:02:30+03:00"),  # 150 s after; the day's latest
        _m("body_fat_pct", 19.0, "2026-10-08T08:00:00+03:00"),
        _m("weight", 80.50, "2026-10-09T07:00:00+03:00"),
        _m("weight", 78.00, "2026-10-29T07:00:00+03:00"),
    ):
        await _put(alice_api, body)
    # Bob's rows (America/Los_Angeles) on the same days, and a body fat 120 s from Alice's 10-02
    # weight: none of it may reach Alice's answer.
    for body in (
        _m("weight", 90.00, "2026-10-01T07:00:00-07:00"),
        _m("weight", 91.00, "2026-10-02T07:00:00-07:00"),
        _m("body_fat_pct", 25.0, "2026-10-02T07:02:00+03:00"),
        _m("weight", 60.00, "2026-10-29T07:00:00+03:00"),
    ):
        await _put(bob_api, body)


def _point(day: str, weight: float, trend: float) -> dict[str, Any]:
    return {"date": day, "weight_kg": weight, "trend_kg": trend}


# Plan 3.3, the arithmetic in `tests/unit/modules/body/test_trend.py`: trend exact, then half up.
P01 = _point("2026-10-01", 80.0, 80.0)  # 80.00
P02 = _point("2026-10-02", 81.0, 80.1)  # 80.00 + 0.1 x 1.00 = 80.100
P04 = _point("2026-10-04", 79.0, 79.99)  # 80.100 - 0.1 x 1.100 = 79.9900
P08 = _point("2026-10-08", 79.9, 79.98)  # 79.9900 - 0.1 x 0.0900 = 79.98100
P09 = _point("2026-10-09", 80.5, 80.03)  # 79.98100 + 0.1 x 0.51900 = 80.032900
P29 = _point("2026-10-29", 78.0, 79.83)  # 80.032900 - 0.1 x 2.032900 = 79.8296100
# Plan 3.4: 80.00 x 0.80 = 64.00 at the weight's time; 63.90 measured (79.00 x 0.80 = 63.20 not
# derived); the earlier of two weights 150 s away: 80.10 x 0.81 = 64.8810 -> 64.88.
LEAN = [
    {"measured_at": "2026-10-01T04:00:00Z", "lean_mass_kg": 64.0, "derived": True},
    {"measured_at": "2026-10-04T06:03:00Z", "lean_mass_kg": 63.9, "derived": False},
    {"measured_at": "2026-10-08T04:57:30Z", "lean_mass_kg": 64.88, "derived": True},
]


async def test_the_trend_answers_the_fixture(
    app: FastAPI, sessionmaker: async_sessionmaker[AsyncSession], alice: Account, bob: Account
) -> None:
    async with signed_in(app, alice) as as_alice, signed_in(app, bob) as as_bob:
        await _write_the_fixture(as_alice, as_bob)
        whole = await _get(as_alice, TREND, **{"from": "2026-10-01", "to": "2026-10-29"})
        bob_trend = await _get(as_bob, TREND, **{"from": "2026-10-01", "to": "2026-10-29"})
    # 7-day: T(10-29) - T(10-22, carried from 10-09) = 79.8296100 - 80.032900 = -0.2032900
    # 28-day: T(10-29) - T(10-01) = 79.8296100 - 80.00 = -0.1703900
    assert whole == {
        "timezone": "Europe/Istanbul",
        "from": "2026-10-01",
        "to": "2026-10-29",
        "alpha": 0.1,
        "latest": P29,
        "change_7d_kg": -0.2,
        "change_28d_kg": -0.17,
        "points": [P01, P02, P04, P08, P09, P29],
        "lean_mass": LEAN,
    }
    # Bob's own: 90.00, then 90.00 + 0.1 x 1.00 = 90.10 (his 10-02 in his zone), then 60.00 on
    # 10-28 in his zone (04:00 UTC): 90.10 - 0.1 x 30.10 = 87.09; no weight near his body fat.
    assert bob_trend["timezone"] == "America/Los_Angeles"
    assert bob_trend["points"] == [
        _point("2026-10-01", 90.0, 90.0),
        _point("2026-10-02", 91.0, 90.1),
        _point("2026-10-28", 60.0, 87.09),
    ]
    assert bob_trend["lean_mass"] == []


async def test_the_trend_does_not_depend_on_the_range_and_a_gap_keeps_it(
    app: FastAPI, alice: Account, bob: Account
) -> None:
    async with signed_in(app, alice) as as_alice, signed_in(app, bob) as as_bob:
        await _write_the_fixture(as_alice, as_bob)
        middle = await _get(as_alice, TREND, **{"from": "2026-10-08", "to": "2026-10-12"})
        gap = await _get(as_alice, TREND, **{"from": "2026-10-10", "to": "2026-10-28"})
        before = await _get(as_alice, TREND, **{"from": "2026-09-01", "to": "2026-09-30"})
        default = await _get(as_alice, TREND)
    # The same days as in the whole range, seeded at 10-01, not at `from`. 7-day at 10-12:
    # T(10-12, carried from 10-09) - T(10-05, carried from 10-04) = 80.032900 - 79.9900 = 0.0429.
    # 28-day: nothing on or before 09-14.
    assert middle == {
        "timezone": "Europe/Istanbul",
        "from": "2026-10-08",
        "to": "2026-10-12",
        "alpha": 0.1,
        "latest": P09,
        "change_7d_kg": 0.04,
        "change_28d_kg": None,
        "points": [P08, P09],
        "lean_mass": LEAN[2:],
    }
    # No weight from 10-10 to 10-28: no point, and the trend stays at 10-09's 80.032900, so the
    # 7-day change is 0; 28 days before 10-28 (09-30) there is no weight.
    assert (gap["points"], gap["latest"], gap["lean_mass"]) == ([], P09, [])
    assert (gap["change_7d_kg"], gap["change_28d_kg"]) == (0.0, None)
    assert (before["points"], before["latest"], before["lean_mass"]) == ([], None, [])
    assert (before["change_7d_kg"], before["change_28d_kg"]) == (None, None)
    # Defaults: `to` is today in Istanbul (10-30, while UTC is still on 10-29), `from` 89 days
    # earlier. 28-day: T(10-30) - T(10-02) = 79.8296100 - 80.100 = -0.2703900.
    assert (default["from"], default["to"]) == ("2026-08-02", "2026-10-30")
    assert (default["change_7d_kg"], default["change_28d_kg"]) == (-0.2, -0.27)
    assert default["points"] == [P01, P02, P04, P08, P09, P29]


async def test_a_range_s_edge_does_not_change_a_pairing(app: FastAPI, alice: Account) -> None:
    """A body fat just outside the range, exactly 300 s from a weight inside it, pairs with a
    nearer weight further out: the range shows nothing, as the whole history does."""
    async with signed_in(app, alice) as api:
        for body in (
            _m("weight", 71.00, "2026-11-01T23:54:59+03:00"),  # 1 s before the body fat
            _m("body_fat_pct", 20.0, "2026-11-01T23:55:00+03:00"),
            _m("weight", 70.00, "2026-11-02T00:00:00+03:00"),  # 300 s after, in the range
            _m("weight", 69.00, "2026-11-03T23:59:59+03:00"),  # 300 s before, in the range
            _m("body_fat_pct", 25.0, "2026-11-04T00:04:59+03:00"),
            _m("weight", 68.00, "2026-11-04T00:05:01+03:00"),  # 2 s after the body fat
        ):
            await _put(api, body)
        whole = await _get(api, TREND, **{"from": "2026-11-01", "to": "2026-11-04"})
        inside = await _get(api, TREND, **{"from": "2026-11-02", "to": "2026-11-03"})
    # 71.00 x 0.80 = 56.80 and 68.00 x 0.75 = 51.00, both outside 11-02..11-03.
    assert whole["lean_mass"] == [
        {"measured_at": "2026-11-01T20:54:59Z", "lean_mass_kg": 56.8, "derived": True},
        {"measured_at": "2026-11-03T21:05:01Z", "lean_mass_kg": 51.0, "derived": True},
    ]
    assert inside["lean_mass"] == []


async def test_a_body_fat_just_before_from_pairs_with_a_weight_inside_the_range(
    app: FastAPI, alice: Account, bob: Account
) -> None:
    """The other direction of the edge test (P9.1 QA finding 1): a body fat 120 s before `from`
    pairs with a weight inside the range, and its derived lean mass is in the answer."""
    async with signed_in(app, alice) as as_alice, signed_in(app, bob) as as_bob:
        await _put(as_alice, _m("body_fat_pct", 20.0, "2026-11-01T23:58:00+03:00"))
        await _put(as_alice, _m("weight", 70.00, "2026-11-02T00:00:00+03:00"))  # in the range
        # Bob's weight, 60 s from Alice's body fat: never hers to pair with.
        await _put(as_bob, _m("weight", 90.00, "2026-11-01T23:59:00+03:00"))
        inside = await _get(as_alice, TREND, **{"from": "2026-11-02", "to": "2026-11-03"})
    # 70.00 x 0.80 = 56.00, at the weight's time, local midnight of 11-02.
    assert inside["lean_mass"] == [
        {"measured_at": "2026-11-01T21:00:00Z", "lean_mass_kg": 56.0, "derived": True}
    ]


async def test_the_user_s_zone_decides_the_day(app: FastAPI, alice: Account, bob: Account) -> None:
    async with signed_in(app, alice) as as_alice, signed_in(app, bob) as as_bob:
        late = await _put(as_alice, _m("weight", 80.0, "2026-10-18T23:30:00+03:00"))
        after_midnight = await _put(as_alice, _m("weight", 79.0, "2026-10-19T00:30:00+03:00"))
        bobs = await _put(as_bob, _m("weight", 90.0, "2026-10-18T23:30:00-07:00"))
        # Both of Alice's are on 10-18 in UTC (20:30 and 21:30), Bob's on 10-19 (06:30).
        alice_trend = await _get(as_alice, TREND, **{"from": "2026-10-18", "to": "2026-10-19"})
        alice_19 = await _get(as_alice, MEASUREMENTS, **{"from": "2026-10-19", "to": "2026-10-19"})
        alice_18 = await _get(as_alice, MEASUREMENTS, **{"from": "2026-10-18", "to": "2026-10-18"})
        bob_trend = await _get(as_bob, TREND, **{"from": "2026-10-18", "to": "2026-10-18"})
        bob_18 = await _get(as_bob, MEASUREMENTS, **{"from": "2026-10-18", "to": "2026-10-18"})
    # 80.0, then 80.0 - 0.1 x 1.0 = 79.9
    assert alice_trend["points"] == [
        _point("2026-10-18", 80.0, 80.0),
        _point("2026-10-19", 79.0, 79.9),
    ]
    assert alice_19["items"] == [after_midnight]
    assert alice_18["items"] == [late]
    assert bob_trend["points"] == [_point("2026-10-18", 90.0, 90.0)]
    assert bob_18["items"] == [bobs]


async def test_pages_are_stable(app: FastAPI, alice: Account, bob: Account) -> None:
    async with signed_in(app, alice) as as_alice, signed_in(app, bob) as as_bob:
        oldest = await _put(as_alice, _m("weight", 80.0, "2026-10-15T07:00:00Z"))
        await _put(as_bob, _m("weight", 90.0, "2026-10-16T07:00:00Z"))
        middle = await _put(as_alice, _m("weight", 79.8, "2026-10-17T07:00:00Z"))
        # Two rows at one instant: the later id comes first, and a page ends between them.
        tied_low = await _put(as_alice, _m("weight", 79.6, "2026-10-18T07:00:00Z"))
        tied_high = await _put(as_alice, _m("body_fat_pct", 19.0, "2026-10-18T07:00:00Z"))
        newest = await _put(as_alice, _m("weight", 79.4, "2026-10-19T07:00:00Z"))
        await _put(as_bob, _m("weight", 91.0, "2026-10-19T07:00:00Z"))

        page1 = await _get(as_alice, MEASUREMENTS, limit=2)
        # A row written while paging does not shift or repeat the next pages.
        await _put(as_alice, _m("weight", 79.2, "2026-10-20T07:00:00Z"))
        page2 = await _get(as_alice, MEASUREMENTS, limit=2, cursor=page1["next_cursor"])
        page3 = await _get(as_alice, MEASUREMENTS, limit=2, cursor=page2["next_cursor"])
        weights = await _get(as_alice, MEASUREMENTS, kind="weight", limit=3)
        weights2 = await _get(
            as_alice, MEASUREMENTS, kind="weight", limit=3, cursor=weights["next_cursor"]
        )
        ranged = await _get(as_alice, MEASUREMENTS, **{"from": "2026-10-17", "to": "2026-10-18"})
    assert page1["items"] == [newest, tied_high]
    assert page2["items"] == [tied_low, middle]
    assert (page3["items"], page3["next_cursor"]) == ([oldest], None)
    assert [i["value"] for i in weights["items"]] == [79.2, 79.4, 79.6]
    assert (weights2["items"], weights2["next_cursor"]) == ([middle, oldest], None)
    assert (ranged["items"], ranged["next_cursor"]) == ([tied_high, tied_low, middle], None)


async def test_a_measurement_joins_the_day_s_weight_beside_the_day_entry(
    app: FastAPI, alice: Account
) -> None:
    """The existing weight answers keep their shape and read the same day's value; a sample does
    not replace the day entry, so its delete brings the day entry back."""
    summary = {"from": "2026-10-18", "to": "2026-10-18"}
    async with signed_in(app, alice) as api:
        entry = await api.put("/v1/training/body-metrics/2026-10-18", json={"weight_kg": 78.4})
        assert entry.json() == {"date": "2026-10-18", "weight_kg": 78.4}
        sample = await _put(api, _m("weight", 78.0, "2026-10-18T21:00:00+03:00"))
        listed = await _get(api, "/v1/training/body-metrics")
        stats = await _get(api, "/v1/stats/summary", **summary)
        trend = await _get(api, TREND, **summary)
        assert (await api.delete(f"{MEASUREMENTS}/{sample['id']}")).status_code == 204
        listed_after = await _get(api, "/v1/training/body-metrics")
        stats_after = await _get(api, "/v1/stats/summary", **summary)
        trend_after = await _get(api, TREND, **summary)
    assert listed == {"items": [{"date": "2026-10-18", "weight_kg": 78.0}]}
    assert stats["body"]["last_kg"] == 78.0
    assert trend["latest"] == _point("2026-10-18", 78.0, 78.0)
    assert listed_after == {"items": [{"date": "2026-10-18", "weight_kg": 78.4}]}
    assert stats_after["body"]["last_kg"] == 78.4
    assert trend_after["latest"] == _point("2026-10-18", 78.4, 78.4)


async def test_the_routes_refuse(app: FastAPI, alice: Account) -> None:
    async with signed_in(app, alice) as api:
        for body in (
            _m("weight", 78.4, "2026-10-18T07:42:10"),  # no offset
            _m("weight", 0, "2026-10-18T07:42:10Z"),
            _m("weight", 500, "2026-10-18T07:42:10Z"),
            _m("body_fat_pct", 100, "2026-10-18T07:42:10Z"),  # below 500, not below 100
            _m("weight", 78.123, "2026-10-18T07:42:10Z"),
            _m("height", 180, "2026-10-18T07:42:10Z"),
            {**_m("weight", 78.4, "2026-10-18T07:42:10Z"), "source": "apple_health"},
            {"kind": "weight", "value": 78.4},
        ):
            response = await api.put(MEASUREMENTS, json=body)
            assert response.status_code == 422, (body, response.text)
        bad_range = {"from": "2026-10-19", "to": "2026-10-18"}
        for path, params in (
            (MEASUREMENTS, bad_range),
            (MEASUREMENTS, {"cursor": "not-a-cursor"}),
            (MEASUREMENTS, {"cursor": "eyJpZCI6IDF9"}),  # {"id": 1}: no time
            (TREND, bad_range),
        ):
            response = await api.get(path, params=params)
            assert response.status_code == 400, (path, params, response.text)
        assert (await api.get(MEASUREMENTS, params={"limit": 0})).status_code == 422
        assert (await api.get(MEASUREMENTS, params={"limit": 501})).status_code == 422
        assert (await api.get(MEASUREMENTS, params={"kind": "height"})).status_code == 422
        assert (await _get(api, MEASUREMENTS))["items"] == []  # nothing refused was stored
    async with client(app) as anonymous:
        put = await anonymous.put(MEASUREMENTS, json=_m("weight", 78.4, "2026-10-18T07:42:10Z"))
        assert put.status_code == 401
        for path in (MEASUREMENTS, TREND):
            assert (await anonymous.get(path)).status_code == 401
        assert (await anonymous.delete(f"{MEASUREMENTS}/1")).status_code == 401
