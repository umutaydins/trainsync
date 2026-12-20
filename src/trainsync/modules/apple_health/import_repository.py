"""The imports of an Apple Health export (P9.3, ADR 0050; ADR 0035: every read and write is the
user's).

Some reads and writes are not scoped to a user, each on purpose: an upload's request names its
import by its token alone (`import_for_token`, `count_piece`); the bound on all files together sums
the sizes of every user's imports that have not ended (`open_bytes`), a number and nothing else;
the worker's read names its import by its id alone, as the queue gave it (`claim`, `beat`,
`held_for_read`), and the sweep and the stack's alert go through every user's imports by their
state and times (`expire_uploads`, `fail_stale_reads`, `queued_before`, `delete_ended`,
`known_ids`, `waiting_since`).

Locks (`docs/log/P9.3-brief.md`, Plan, 3.8): a piece's count, a cancel, a new token, the claim, a
heartbeat and the sweep take the import's row alone; a batch of the read takes it after the user's
row; the deletion of an account takes the user's open imports after the user's row.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Select, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.apple_health.import_schemas import ROW_DAYS, UPLOAD_HOURS
from trainsync.modules.apple_health.models import (
    MAX_READS,
    OPEN_STATES,
    HealthImport,
    ImportFault,
    ImportState,
)
from trainsync.modules.auth.models import User

_OPEN = [state.value for state in OPEN_STATES]
_CLAIMABLE = (ImportState.QUEUED.value, ImportState.READING.value)


async def import_for_token(
    session: AsyncSession, token_hash: bytes, import_id: int, now: datetime
) -> HealthImport | None:
    """The import `import_id` if its token has this SHA-256, its upload has not run out and its
    account is not marked deleted. An import that has ended has no token, so it is never found."""
    found: HealthImport | None = await session.scalar(_for_token(token_hash, import_id, now))
    return found


@dataclass(frozen=True, slots=True)
class PieceCount:
    """The import after a piece's count, and whether the piece was counted: it was not when the
    upload stood elsewhere by then."""

    row: HealthImport
    counted: bool


async def count_piece(
    session: AsyncSession,
    token_hash: bytes,
    import_id: int,
    offset: int,
    length: int,
    now: datetime,
) -> PieceCount | None:
    """Counts a piece of `length` bytes stored at `offset`, under the import's row: `None` when the
    token no longer opens the import (it ended, ran out, was replaced, or the account went since
    the piece was let in). The last piece makes the import `queued`."""
    row: HealthImport | None = await session.scalar(
        _for_token(token_hash, import_id, now).with_for_update(of=HealthImport, key_share=True)
    )
    if row is None:
        return None
    if row.state != ImportState.UPLOADING or row.received_bytes != offset:
        return PieceCount(row, counted=False)
    row.received_bytes = offset + length
    if row.received_bytes == row.size_bytes:
        row.state = ImportState.QUEUED.value
        row.uploaded_at = now
    await session.flush()
    return PieceCount(row, counted=True)


async def open_bytes(session: AsyncSession) -> int:
    """The bytes of every import that has not ended, of all users: their files lie on the disk."""
    total = await session.scalar(
        select(func.coalesce(func.sum(HealthImport.size_bytes), 0)).where(
            HealthImport.state.in_(_OPEN)
        )
    )
    return int(total or 0)


def _for_token(token_hash: bytes, import_id: int, now: datetime) -> Select[HealthImport]:
    return (
        select(HealthImport)
        .join(User, User.id == HealthImport.user_id)
        .where(
            HealthImport.token_hash == token_hash,
            HealthImport.id == import_id,
            HealthImport.expires_at > now,
            User.deleted_at.is_(None),
        )
    )


class ImportRepository:
    """The imports of one user."""

    def __init__(self, session: AsyncSession, user_id: int) -> None:
        self._session = session
        self._user_id = user_id

    async def open_one(self) -> HealthImport | None:
        """The user's import that has not ended, if any: there is one at most."""
        found: HealthImport | None = await self._session.scalar(
            select(HealthImport).where(
                HealthImport.user_id == self._user_id, HealthImport.state.in_(_OPEN)
            )
        )
        return found

    async def opened_since(self, since: datetime) -> list[datetime]:
        """When the user opened each import after `since`, oldest first, however it went on."""
        found = await self._session.scalars(
            select(HealthImport.created_at)
            .where(HealthImport.user_id == self._user_id, HealthImport.created_at > since)
            .order_by(HealthImport.created_at)
        )
        return list(found)

    async def add(self, size: int, token_hash: bytes, now: datetime) -> HealthImport:
        """A new import, uploading until `UPLOAD_HOURS` after `now`. Raises `IntegrityError` when
        the user has one that has not ended."""
        row = HealthImport(
            user_id=self._user_id,
            state=ImportState.UPLOADING.value,
            token_hash=token_hash,
            size_bytes=size,
            created_at=now,
            expires_at=now + timedelta(hours=UPLOAD_HOURS),
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def get(self, import_id: int) -> HealthImport | None:
        found: HealthImport | None = await self._session.scalar(
            select(HealthImport).where(
                HealthImport.user_id == self._user_id, HealthImport.id == import_id
            )
        )
        return found

    async def listed(self, now: datetime) -> list[HealthImport]:
        """The user's imports newest first: those that have not ended, and those that ended within
        `ROW_DAYS`."""
        found = await self._session.scalars(
            select(HealthImport)
            .where(
                HealthImport.user_id == self._user_id,
                (HealthImport.finished_at.is_(None))
                | (HealthImport.finished_at > now - timedelta(days=ROW_DAYS)),
            )
            .order_by(HealthImport.id.desc())
        )
        return list(found)

    async def locked(self, import_id: int) -> HealthImport | None:
        """The import, its row held to the commit."""
        found: HealthImport | None = await self._session.scalar(
            select(HealthImport)
            .where(HealthImport.user_id == self._user_id, HealthImport.id == import_id)
            .with_for_update(key_share=True)
        )
        return found

    async def end(self, row: HealthImport, state: ImportState, now: datetime) -> None:
        """Ends an import that has not: its token goes with it."""
        row.state = state.value
        row.token_hash = None
        row.finished_at = now
        await self._session.flush()

    async def ids(self) -> list[int]:
        """The ids of every import of the user's, however it stands: the directories a purge
        removes."""
        found = await self._session.scalars(
            select(HealthImport.id).where(HealthImport.user_id == self._user_id)
        )
        return list(found)

    async def cancel_open(self, now: datetime) -> list[int]:
        """Cancels every import of the user that has not ended: their ids."""
        cancelled = await self._session.scalars(
            update(HealthImport)
            .where(HealthImport.user_id == self._user_id, HealthImport.state.in_(_OPEN))
            .values(state=ImportState.CANCELLED.value, token_hash=None, finished_at=now)
            .returning(HealthImport.id)
        )
        return list(cancelled)


# ---------------------------------------------------------------- the worker's read (part 3)


@dataclass(frozen=True, slots=True)
class Claim:
    """A read taken up: its import, whose user, which attempt, the file's bytes and the user's
    time zone as it was then. `outcome` says why there is none: the import is gone (`gone`), its
    upload has not ended (`not_queued`), it has ended (`ended`), or it was read too often
    (`stopped_too_often`, failed by this claim)."""

    import_id: int
    user_id: int = 0
    attempt: int = 0
    size: int = 0
    timezone: str = "UTC"
    outcome: str | None = None


async def claim(session: AsyncSession, import_id: int, now: datetime) -> Claim:
    """Takes up the read of an import that is queued, or that a stopped or killed worker was
    reading: `reading`, one more attempt, nothing read yet. The claim after `MAX_READS` fails it
    (`stopped_too_often`). Under the import's row alone."""
    row: HealthImport | None = await session.scalar(
        select(HealthImport).where(HealthImport.id == import_id).with_for_update(key_share=True)
    )
    if row is None:
        return Claim(import_id, outcome="gone")
    if row.state == ImportState.UPLOADING.value:
        return Claim(import_id, row.user_id, outcome="not_queued")
    if row.state not in _CLAIMABLE:
        return Claim(import_id, row.user_id, outcome="ended")
    row.attempts += 1
    if row.attempts > MAX_READS:
        fail(row, ImportFault.STOPPED_TOO_OFTEN, now)
        await session.flush()
        return Claim(import_id, row.user_id, row.attempts, outcome="stopped_too_often")
    row.state = ImportState.READING.value
    row.read_bytes = 0
    row.counts = {}
    row.started_at = now
    row.heartbeat_at = now
    await session.flush()
    timezone = await session.scalar(select(User.timezone).where(User.id == row.user_id))
    return Claim(import_id, row.user_id, row.attempts, row.size_bytes, timezone or "UTC")


def fail(row: HealthImport, fault: ImportFault, now: datetime) -> None:
    """Ends an import that has not ended as failed: its token goes with it."""
    row.state = ImportState.FAILED.value
    row.error = fault.value
    row.token_hash = None
    row.finished_at = now


async def beat(
    session: AsyncSession, import_id: int, attempt: int, read_bytes: int, now: datetime
) -> bool:
    """How far the read has come, and that it is alive: whether the import is still being read
    by this attempt. A cancel, the deletion of the account and the sweep end it."""
    found = await session.scalar(
        update(HealthImport)
        .where(
            HealthImport.id == import_id,
            HealthImport.state == ImportState.READING.value,
            HealthImport.attempts == attempt,
        )
        .values(read_bytes=read_bytes, heartbeat_at=now)
        .returning(HealthImport.id)
    )
    return found is not None


async def held_for_read(session: AsyncSession, read: Claim) -> HealthImport | None:
    """The import, its row held to the commit, while this attempt reads it: `None` once it has
    ended or another attempt took it up."""
    found: HealthImport | None = await session.scalar(
        select(HealthImport)
        .where(
            HealthImport.id == read.import_id,
            HealthImport.user_id == read.user_id,
            HealthImport.state == ImportState.READING.value,
            HealthImport.attempts == read.attempt,
        )
        .with_for_update(key_share=True)
    )
    return found


async def has_ended(session: AsyncSession, import_id: int) -> bool:
    """Whether the import has ended or is gone."""
    state = await session.scalar(select(HealthImport.state).where(HealthImport.id == import_id))
    return state is None or state not in _OPEN


async def waiting_since(session: AsyncSession) -> tuple[datetime | None, datetime | None]:
    """The oldest heartbeat of the imports being read, and when the one that has waited longest
    for its read was queued, of all users: what the stack's alert reads (P9.3, part 3)."""
    heartbeat = await session.scalar(
        select(func.min(HealthImport.heartbeat_at)).where(
            HealthImport.state == ImportState.READING.value
        )
    )
    queued_at = await session.scalar(
        select(func.min(HealthImport.uploaded_at)).where(
            HealthImport.state == ImportState.QUEUED.value
        )
    )
    return heartbeat, queued_at


# ---------------------------------------------------------------- the sweep (part 3)


@dataclass(frozen=True, slots=True)
class Ended:
    import_id: int
    user_id: int


async def expire_uploads(session: AsyncSession, now: datetime) -> list[Ended]:
    """Ends every upload whose time ran out: `expired`, without its token."""
    rows = await session.execute(
        update(HealthImport)
        .where(HealthImport.state == ImportState.UPLOADING.value, HealthImport.expires_at <= now)
        .values(state=ImportState.EXPIRED.value, token_hash=None, finished_at=now)
        .returning(HealthImport.id, HealthImport.user_id)
    )
    return [Ended(*row) for row in rows]


async def fail_stale_reads(session: AsyncSession, before: datetime, now: datetime) -> list[Ended]:
    """Fails every read whose last heartbeat came before `before`: its worker stopped, and no
    worker took it up again (`worker_stopped`)."""
    rows = await session.execute(
        update(HealthImport)
        .where(HealthImport.state == ImportState.READING.value, HealthImport.heartbeat_at < before)
        .values(
            state=ImportState.FAILED.value,
            error=ImportFault.WORKER_STOPPED.value,
            token_hash=None,
            finished_at=now,
        )
        .returning(HealthImport.id, HealthImport.user_id)
    )
    return [Ended(*row) for row in rows]


async def queued_before(session: AsyncSession, before: datetime) -> list[int]:
    """The imports that have waited for their read since before `before`."""
    rows = await session.scalars(
        select(HealthImport.id)
        .where(HealthImport.state == ImportState.QUEUED.value, HealthImport.uploaded_at < before)
        .order_by(HealthImport.id)
    )
    return list(rows)


async def delete_ended(session: AsyncSession, before: datetime) -> int:
    """Deletes the rows of the imports that ended at or before `before`: how many."""
    deleted = await session.scalars(
        delete(HealthImport).where(HealthImport.finished_at <= before).returning(HealthImport.id)
    )
    return len(deleted.all())


async def known_ids(session: AsyncSession, import_ids: list[int]) -> dict[int, bool]:
    """Of `import_ids`, those that have a row, and whether it has not ended."""
    rows = await session.execute(
        select(HealthImport.id, HealthImport.state.in_(_OPEN)).where(
            HealthImport.id.in_(import_ids)
        )
    )
    return {import_id: bool(is_open) for import_id, is_open in rows}
