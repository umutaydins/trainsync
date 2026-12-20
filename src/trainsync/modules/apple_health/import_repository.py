"""The imports of an Apple Health export (P9.3, ADR 0050; ADR 0035: every read and write is the
user's).

Two reads are not scoped to a user, each on purpose: an upload's request names its import by its
token alone (`import_for_token`, `count_piece`), and the bound on all files together sums the
sizes of every user's imports that have not ended (`open_bytes`), a number and nothing else.

Locks (`docs/log/P9.3-brief.md`, Plan, 3.8): a piece's count, a cancel and a new token take the
import's row alone; the deletion of an account takes the user's open imports after the user's row.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Select, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.apple_health.import_schemas import ROW_DAYS, UPLOAD_HOURS
from trainsync.modules.apple_health.models import (
    OPEN_STATES,
    HealthImport,
    ImportState,
)
from trainsync.modules.auth.models import User

_OPEN = [state.value for state in OPEN_STATES]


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

    async def cancel_open(self, now: datetime) -> list[int]:
        """Cancels every import of the user that has not ended: their ids."""
        cancelled = await self._session.scalars(
            update(HealthImport)
            .where(HealthImport.user_id == self._user_id, HealthImport.state.in_(_OPEN))
            .values(state=ImportState.CANCELLED.value, token_hash=None, finished_at=now)
            .returning(HealthImport.id)
        )
        return list(cancelled)
