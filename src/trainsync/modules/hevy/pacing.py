"""Hevy's per-account limits on routine writes, as sliding logs (P9.17; ADR 0040, "Routine
push"). Pure.

Hevy allows each account 40 routine creates, 20 routine updates and 20 folder creates per 5
minutes (the spec's context); when its window starts is not known, so a fixed clock window could
send twice the limit across an edge, and the `429` that follows would close the shared budget for
every user. The log of each kind holds the times of its writes within the last 5 minutes, kept
on the connection (`hevy_connections.routine_writes`, ISO 8601 texts by kind) and read and written
under the connection's lock before each write. A write that would pass the limit is not sent: the
job waits until the oldest logged write of that kind leaves the window, plus a second. A time
counts from the decision, so a call that never went out still counts until it leaves.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum


class WriteKind(StrEnum):
    FOLDER_CREATE = "folder_create"
    ROUTINE_CREATE = "routine_create"
    ROUTINE_UPDATE = "routine_update"


ROUTINE_CREATES = 40
ROUTINE_UPDATES = 20
FOLDER_CREATES = 20
LIMITS: Mapping[WriteKind, int] = {
    WriteKind.FOLDER_CREATE: FOLDER_CREATES,
    WriteKind.ROUTINE_CREATE: ROUTINE_CREATES,
    WriteKind.ROUTINE_UPDATE: ROUTINE_UPDATES,
}
WINDOW = timedelta(minutes=5)
# Waited beyond the oldest write's leaving, so the next try is past the edge.
MARGIN = timedelta(seconds=1)


@dataclass(frozen=True, slots=True)
class Pace:
    kept: tuple[datetime, ...]  # the kind's writes in the window, oldest first, `now` included
    resume_at: datetime | None  # None: the write may go now


@dataclass(frozen=True, slots=True)
class WriteDecision:
    log: dict[str, list[str]]  # every kind cut to the window, the write appended when allowed
    resume_at: datetime | None


def decide(times: Sequence[datetime], limit: int, now: datetime) -> Pace:
    """Whether one more write fits: with `limit` writes in the window, not before the oldest
    leaves it, plus `MARGIN`."""
    kept = _in_window(times, now)
    if len(kept) >= limit:
        return Pace(kept, kept[0] + WINDOW + MARGIN)
    return Pace((*kept, now), None)


def decide_write(log: Mapping[str, Sequence[str]], kind: WriteKind, now: datetime) -> WriteDecision:
    """`decide` for one kind of the connection's log; the log to store either way."""
    cut: dict[str, list[str]] = {}
    resume_at: datetime | None = None
    for name in WriteKind:
        times = [datetime.fromisoformat(t) for t in log.get(name.value, ())]
        if name is kind:
            pace = decide(times, LIMITS[name], now)
            kept, resume_at = pace.kept, pace.resume_at
        else:
            kept = _in_window(times, now)
        if kept:
            cut[name.value] = [t.isoformat() for t in kept]
    return WriteDecision(cut, resume_at)


def _in_window(times: Sequence[datetime], now: datetime) -> tuple[datetime, ...]:
    """The times younger than `WINDOW`, oldest first: one exactly 5 minutes old has left."""
    return tuple(sorted(t for t in times if t > now - WINDOW))
