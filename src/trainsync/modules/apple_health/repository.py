"""A user's health token (P9.2, ADR 0049; ADR 0035: every write is the user's), and the user's row
that every writer of Apple Health's samples and totals holds (P9.3, ADR 0050).

Every transaction that writes a user's samples or totals from the phone, or changes their token,
takes the token's row first and holds it to its end: one user's writers take turns. Two that write
the same rows in another order would deadlock without it, and a new token would be handed out while
a request under the old one is still writing.

The import of an export writes the same samples, and its user may have no token: so the ingest then
takes the user's row as well, and every batch of an import takes it first (`hold_user`). The order
is token, user, import: the ingest's and the import's, and the deletion of the account's
(`docs/log/P9.3-brief.md`, Plan, 3.8).
"""

from datetime import datetime

from sqlalchemy import Boolean, delete, func, literal_column, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.apple_health.models import HealthIngestToken
from trainsync.modules.auth.models import User


class HealthTokenRepository:
    def __init__(self, session: AsyncSession, user_id: int) -> None:
        self._session = session
        self._user_id = user_id

    async def get(self) -> HealthIngestToken | None:
        found: HealthIngestToken | None = await self._session.scalar(
            select(HealthIngestToken).where(HealthIngestToken.user_id == self._user_id)
        )
        return found

    async def put(self, token_hash: bytes, now: datetime) -> bool:
        """Store a new token's SHA-256 in place of the one before, which finds nothing from the
        commit on; both times start anew. Whether there was one before."""
        fresh = {
            "token_hash": token_hash,
            "created_at": now,
            "last_request_at": None,
            "last_data_at": None,
        }
        stmt = (
            insert(HealthIngestToken)
            .values(user_id=self._user_id, **fresh)
            .on_conflict_do_update(index_elements=[HealthIngestToken.user_id], set_=fresh)
        )
        # A row this statement inserted has xmax 0.
        replaced = await self._session.scalar(stmt.returning(literal_column("xmax <> 0", Boolean)))
        return bool(replaced)

    async def remove(self) -> bool:
        """Delete the token: it finds nothing from the commit on. `False` when none is set."""
        removed = await self._session.scalar(
            delete(HealthIngestToken)
            .where(HealthIngestToken.user_id == self._user_id)
            .returning(HealthIngestToken.user_id)
        )
        return removed is not None

    async def store_request(self, at: datetime, *, brought_data: bool) -> None:
        """A request with this token arrived `at`, and brought something that could be used or
        not. Neither time moves back: the request that arrived first can be stored last."""
        t = HealthIngestToken
        # GREATEST skips a NULL: the first time is stored as it is.
        times = {"last_request_at": func.greatest(t.last_request_at, at)}
        if brought_data:
            times["last_data_at"] = func.greatest(t.last_data_at, at)
        await self._session.execute(update(t).where(t.user_id == self._user_id).values(**times))


async def user_for_health_token(
    session: AsyncSession, token_hash: bytes, *, lock: bool = False
) -> int | None:
    """The user whose token has this SHA-256, unless the account is marked deleted. The one read
    here that is not scoped to a user: a request names its user by the token alone.

    `lock` holds the token's row until the transaction ends, with the weakest lock that keeps out
    a second one of its kind: `FOR SHARE` would let two requests hold it side by side. After a
    wait for a change of the token the row is looked at again, so a token replaced or removed
    meanwhile finds nobody."""
    stmt = (
        select(HealthIngestToken.user_id)
        .join(User, User.id == HealthIngestToken.user_id)
        .where(HealthIngestToken.token_hash == token_hash, User.deleted_at.is_(None))
    )
    if lock:
        stmt = stmt.with_for_update(of=HealthIngestToken, key_share=True)
    found: int | None = await session.scalar(stmt)
    return found


async def hold_user(session: AsyncSession, user_id: int) -> bool:
    """Holds the user's row until the transaction ends, unless the account is marked deleted:
    whether it is held. The weakest lock that keeps out a second one of its kind: `FOR SHARE`
    would let two writers hold it side by side, and the purge's `DELETE` waits for it."""
    held = await session.scalar(
        select(User.id)
        .where(User.id == user_id, User.deleted_at.is_(None))
        .with_for_update(key_share=True)
    )
    return held is not None
