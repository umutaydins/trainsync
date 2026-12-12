"""P9.17, R2 and acceptance row 6: Hevy's per-account limits as sliding logs (`pacing.py`, plan
3, "Pacing"): 40 routine creates, 20 routine updates and 20 folder creates in any 5 minutes."""

from datetime import UTC, datetime, timedelta

import pytest

from trainsync.modules.hevy.pacing import WINDOW, WriteKind, decide, decide_write

NOW = datetime(2026, 12, 12, 18, 0, tzinfo=UTC)
SECOND = timedelta(seconds=1)
# Hevy's documented numbers (the spec's context), written out.
HEVY_LIMITS = {
    WriteKind.ROUTINE_CREATE: 40,
    WriteKind.ROUTINE_UPDATE: 20,
    WriteKind.FOLDER_CREATE: 20,
}


def _times(count: int, oldest: datetime) -> list[datetime]:
    """`count` writes, a second apart from `oldest` on."""
    return [oldest + i * SECOND for i in range(count)]


@pytest.mark.parametrize("kind", list(WriteKind), ids=lambda kind: str(kind))
def test_the_window_and_its_edge(kind: WriteKind) -> None:
    limit = HEVY_LIMITS[kind]
    oldest = NOW - timedelta(minutes=4)
    log = {kind.value: [t.isoformat() for t in _times(limit - 1, oldest)]}

    allowed = decide_write(log, kind, NOW)
    assert allowed.resume_at is None
    assert len(allowed.log[kind.value]) == limit
    assert allowed.log[kind.value][-1] == NOW.isoformat()

    refused = decide_write(allowed.log, kind, NOW)
    assert refused.resume_at == oldest + WINDOW + SECOND
    assert refused.log == allowed.log  # nothing appended

    # The oldest leaves the window when it is exactly 5 minutes old, not a microsecond before.
    assert decide_write(allowed.log, kind, oldest + WINDOW).resume_at is None
    later = oldest + WINDOW - timedelta(microseconds=1)
    assert decide_write(allowed.log, kind, later).resume_at == oldest + WINDOW + SECOND


def test_the_kinds_count_apart() -> None:
    full = [t.isoformat() for t in _times(20, NOW - timedelta(minutes=1))]
    log = {WriteKind.ROUTINE_UPDATE.value: full, WriteKind.FOLDER_CREATE.value: full}

    assert decide_write(log, WriteKind.ROUTINE_UPDATE, NOW).resume_at is not None
    assert decide_write(log, WriteKind.FOLDER_CREATE, NOW).resume_at is not None
    created = decide_write(log, WriteKind.ROUTINE_CREATE, NOW)
    assert created.resume_at is None
    assert created.log[WriteKind.ROUTINE_CREATE.value] == [NOW.isoformat()]


def test_every_kind_is_cut_to_the_window() -> None:
    old = (NOW - WINDOW).isoformat()
    young = (NOW - WINDOW + SECOND).isoformat()
    log = {
        WriteKind.ROUTINE_UPDATE.value: [old, young],
        WriteKind.FOLDER_CREATE.value: [old],
    }

    decided = decide_write(log, WriteKind.ROUTINE_CREATE, NOW)

    assert decided.log == {
        WriteKind.ROUTINE_UPDATE.value: [young],
        WriteKind.ROUTINE_CREATE.value: [NOW.isoformat()],
    }


def test_decide_keeps_the_order_of_time() -> None:
    times = [NOW - 3 * SECOND, NOW - 9 * SECOND, NOW - 6 * SECOND]
    decided = decide(times, 3, NOW)
    assert decided.kept == (NOW - 9 * SECOND, NOW - 6 * SECOND, NOW - 3 * SECOND)
    assert decided.resume_at == NOW - 9 * SECOND + WINDOW + SECOND
