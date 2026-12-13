"""A user's Hevy connection and key (ADR 0040, ADR 0035: every read and write is the user's)."""

from datetime import datetime

from sqlalchemy import Boolean, Integer, delete, exists, func, literal_column, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.body.models import MeasurementSource
from trainsync.modules.body.repository import BodyMeasurementRepository
from trainsync.modules.hevy.models import HevyApiKey, HevyConnection, HevyStatus
from trainsync.modules.training.models import WorkoutSource
from trainsync.modules.training.repository import ProgramRepository, WorkoutRepository

# The `last_error` of a connection whose stored key Hevy refused: a fixed word, never Hevy's text.
KEY_REFUSED = "invalid_key"
# One Hevy account, one user (migration 0020).
ACCOUNT_UNIQUE = "uq_hevy_connections_hevy_user_id"


class HevyAccountTakenError(Exception):
    """Another user is connected to this Hevy account."""


class HevyAccountDiffersError(Exception):
    """The user is connected to another Hevy account: disconnect first."""


class HevyDisconnectingError(Exception):
    """The user's connection is being removed; connect again once it is gone."""


class HevyConnectionRepository:
    def __init__(self, session: AsyncSession, user_id: int) -> None:
        self._session = session
        self._user_id = user_id

    async def get(self) -> HevyConnection | None:
        found: HevyConnection | None = await self._session.scalar(
            select(HevyConnection)
            .where(HevyConnection.user_id == self._user_id)
            .execution_options(populate_existing=True)
        )
        return found

    async def connect(
        self, hevy_user_id: str, username: str | None, api_key_enc: bytes, now: datetime
    ) -> tuple[HevyConnection, bool]:
        """Create the connection, or give the user's connection to this Hevy account a new key:
        `active` again, the sync state and `connected_at` kept. `True` when it was created."""
        stmt = insert(HevyConnection).values(
            user_id=self._user_id,
            hevy_user_id=hevy_user_id,
            username=username,
            status=HevyStatus.ACTIVE.value,
            connected_at=now,
        )
        # Only the user's own row for the same Hevy account takes the key, and never while it is
        # being removed; `connected_at` and the sync state are not touched.
        stmt = stmt.on_conflict_do_update(
            index_elements=[HevyConnection.user_id],
            set_={
                "username": stmt.excluded.username,
                "status": HevyStatus.ACTIVE.value,
                "last_error": None,
            },
            where=(HevyConnection.hevy_user_id == stmt.excluded.hevy_user_id)
            & (HevyConnection.status != HevyStatus.DISCONNECTING.value),
        )
        try:
            created = await self._session.scalar(
                stmt.returning(literal_column("xmax = 0", Boolean))
            )
        except IntegrityError as exc:
            if _violates(exc, ACCOUNT_UNIQUE):
                raise HevyAccountTakenError from None
            raise
        if created is None:
            # The row is the user's, but the update's condition refused it.
            existing = await self.get()
            if existing is not None and existing.status == HevyStatus.DISCONNECTING:
                raise HevyDisconnectingError
            raise HevyAccountDiffersError
        key = insert(HevyApiKey).values(user_id=self._user_id, api_key_enc=api_key_enc)
        await self._session.execute(
            key.on_conflict_do_update(
                index_elements=[HevyApiKey.user_id],
                set_={"api_key_enc": key.excluded.api_key_enc},
            )
        )
        connection = await self.get()
        if connection is None:  # pragma: no cover - written in this transaction
            raise LookupError("hevy connection")
        return connection, bool(created)

    async def start_disconnect(self) -> bool:
        """Mark the connection `disconnecting` and delete the key, so no call can be made any
        more. `False` when the user has no connection."""
        marked = await self._session.scalar(
            update(HevyConnection)
            .where(HevyConnection.user_id == self._user_id)
            .values(status=HevyStatus.DISCONNECTING.value)
            .returning(HevyConnection.user_id)
        )
        if marked is None:
            return False
        await self._session.execute(delete(HevyApiKey).where(HevyApiKey.user_id == self._user_id))
        return True

    async def set_push_routines(self, value: bool) -> HevyConnection | None:
        """Switch the routine push (P9.17), also while the connection is `invalid`. `None` when
        there is no connection or it is being removed: then nothing is written."""
        stored = await self._session.scalar(
            update(HevyConnection)
            .where(
                HevyConnection.user_id == self._user_id,
                HevyConnection.status != HevyStatus.DISCONNECTING.value,
            )
            .values(push_routines=value)
            .returning(HevyConnection.user_id)
        )
        return None if stored is None else await self.get()

    async def lock_live(self) -> bool:
        """Hold the user's connection exclusively until the transaction ends (`FOR NO KEY
        UPDATE`), while it is not `disconnecting`: one user's Hevy writers take turns, and a
        disconnect waits for the writer (A39). Every transaction that writes the user's links,
        Hevy workouts, their sets or an exercise made for a link calls this first, before it
        holds any other row. `False` when there is none, or it is being removed: then nothing of
        the user's may be written."""
        found = await self._session.scalar(
            select(HevyConnection.user_id)
            .where(
                HevyConnection.user_id == self._user_id,
                HevyConnection.status != HevyStatus.DISCONNECTING.value,
            )
            # The weakest row lock that conflicts with itself: `FOR SHARE` let two writers of one
            # user hold it side by side, and they deadlocked on the user's `user_data_versions`
            # row (migration 0018) against an exercise made for a link. It also conflicts with
            # the `UPDATE` and the `DELETE` of a disconnect.
            .with_for_update(key_share=True)
        )
        return found is not None

    async def finish_disconnect(self) -> bool:
        """Delete a `disconnecting` connection, and with it the key, the exercise links and the
        raw copies of the Hevy workouts (cascade); then the user's Hevy workouts and their sets
        (P9.14), and the user's Hevy body measurements (P9.16). The exercises the links made stay
        the user's, and so do the workouts logged here and the body measurements of every other
        source (ADR 0040, "Leaving"). `False` when there is none: removed already, or connected
        again, and then nothing is deleted.

        The locks of every writer of the user's Hevy workouts, in their order: the connection
        first (A39), then the user's program rows `FOR KEY SHARE` (P9.17, A7), and only then the
        deletes. The connection's delete reaches the routine mapping (`hevy_routines`) by
        cascade, and so does a program edit's delete of a day: held before the programs, those
        rows would let the two wait for each other."""
        mine = (
            HevyConnection.user_id == self._user_id,
            HevyConnection.status == HevyStatus.DISCONNECTING.value,
        )
        held = await self._session.scalar(
            select(HevyConnection.user_id).where(*mine).with_for_update()
        )
        if held is None:
            return False
        await ProgramRepository(self._session, self._user_id).hold_shared()
        await self._session.execute(delete(HevyConnection).where(*mine))
        await WorkoutRepository(self._session, self._user_id).delete_from(WorkoutSource.HEVY)
        await BodyMeasurementRepository(self._session, self._user_id).delete_source(
            MeasurementSource.HEVY
        )
        return True

    async def start_import(self, now: datetime) -> HevyConnection | None:
        """The connection whose first import runs now, with `backfill_started_at` stored the first
        time only. `None` when there is none, or it is being removed."""
        await self._session.execute(
            update(HevyConnection)
            .where(
                HevyConnection.user_id == self._user_id,
                HevyConnection.status != HevyStatus.DISCONNECTING.value,
                HevyConnection.backfill_started_at.is_(None),
            )
            .values(backfill_started_at=now)
        )
        connection = await self.get()
        if connection is None or connection.status == HevyStatus.DISCONNECTING:
            return None
        return connection

    async def store_import_page(self, page: int, page_count: int, now: datetime) -> None:
        """The import has applied events page `page` of `page_count`: the cursor moves to it, never
        back (two runs at once, or a page read again). The last page finishes the import once:
        `events_since` becomes its start, from which the incremental sync reads."""
        stored = func.coalesce(HevyConnection.backfill_cursor["page"].astext.cast(Integer), 0)
        await self._session.execute(
            update(HevyConnection)
            .where(HevyConnection.user_id == self._user_id, stored < page)
            .values(backfill_cursor={"page": page, "page_count": page_count})
        )
        if page >= page_count:
            await self._session.execute(
                update(HevyConnection)
                .where(
                    HevyConnection.user_id == self._user_id,
                    HevyConnection.backfill_finished_at.is_(None),
                )
                .values(
                    backfill_finished_at=now,
                    events_since=HevyConnection.backfill_started_at,
                    last_synced_at=now,
                )
            )

    async def store_body_synced(self, now: datetime) -> None:
        """A body read has written what it read (P9.16): from now on a run reads every page only
        while page 1 is not newest first."""
        await self._session.execute(
            update(HevyConnection)
            .where(HevyConnection.user_id == self._user_id)
            .values(body_synced_at=now)
        )

    async def store_sync(self, started_at: datetime, now: datetime) -> bool:
        """An incremental sync that started at `started_at` has applied what it read: the next one
        reads from there, less the overlap, and `events_since` never moves back. `False` when there
        is no connection or it is being removed: then nothing is written."""
        stored = await self._session.scalar(
            update(HevyConnection)
            .where(
                HevyConnection.user_id == self._user_id,
                HevyConnection.status != HevyStatus.DISCONNECTING.value,
            )
            .values(
                events_since=func.greatest(HevyConnection.events_since, started_at),
                last_synced_at=now,
            )
            .returning(HevyConnection.user_id)
        )
        return stored is not None

    async def store_webhook_received(self, received_at: datetime) -> bool:
        """Hevy reached trainsync with a delivery the intake stored at `received_at` (P9.15): the
        worker stores it in `last_webhook_at`, which never moves back. `False` when there is no
        connection or it is being removed: then nothing is written."""
        stored = await self._session.scalar(
            update(HevyConnection)
            .where(
                HevyConnection.user_id == self._user_id,
                HevyConnection.status != HevyStatus.DISCONNECTING.value,
            )
            # GREATEST skips a NULL: the first delivery's time is stored as it is.
            .values(last_webhook_at=func.greatest(HevyConnection.last_webhook_at, received_at))
            .returning(HevyConnection.user_id)
        )
        return stored is not None

    async def active_key(self) -> bytes | None:
        """The stored key while the connection is `active`; `None` otherwise."""
        found: bytes | None = await self._session.scalar(
            select(HevyApiKey.api_key_enc)
            .join(HevyConnection, HevyConnection.user_id == HevyApiKey.user_id)
            .where(
                HevyConnection.user_id == self._user_id,
                HevyConnection.status == HevyStatus.ACTIVE.value,
            )
        )
        return found

    async def webhook_secret_set(self) -> bool:
        """Whether the user has a webhook secret (P9.15); never its hash. `False` without a key
        row: none was made, or the connection is being removed."""
        found = await self._session.scalar(
            select(HevyApiKey.webhook_secret_hash.is_not(None)).where(
                HevyApiKey.user_id == self._user_id
            )
        )
        return bool(found)

    async def set_webhook_secret(self, secret_hash: bytes) -> bool | None:
        """Store a new webhook secret's SHA-256 in place of the one before, which finds nothing
        from the commit on (P9.15). `None` when the user has no key row of a connection that is
        not being removed; else whether a secret was set before (a rotation)."""
        before = await self._session.execute(
            select(HevyApiKey.webhook_secret_hash.is_not(None))
            .join(HevyConnection, HevyConnection.user_id == HevyApiKey.user_id)
            .where(
                HevyApiKey.user_id == self._user_id,
                HevyConnection.status != HevyStatus.DISCONNECTING.value,
            )
            # The key row stays until the commit: a disconnect deletes it only afterwards.
            .with_for_update(of=HevyApiKey)
        )
        row = before.first()
        if row is None:
            return None
        await self._session.execute(
            update(HevyApiKey)
            .where(HevyApiKey.user_id == self._user_id)
            .values(webhook_secret_hash=secret_hash)
        )
        return bool(row[0])

    async def clear_webhook_secret(self) -> bool:
        """Remove the user's webhook secret (P9.15). `True` when one was set."""
        removed = await self._session.scalar(
            update(HevyApiKey)
            .where(
                HevyApiKey.user_id == self._user_id,
                HevyApiKey.webhook_secret_hash.is_not(None),
            )
            .values(webhook_secret_hash=None)
            .returning(HevyApiKey.user_id)
        )
        return removed is not None

    async def mark_invalid(self, api_key_enc: bytes) -> bool:
        """Hevy refused `api_key_enc`: the connection is `invalid`, unless a new key was saved
        in the meantime. `True` when a row changed."""
        key_unchanged = exists().where(
            HevyApiKey.user_id == self._user_id, HevyApiKey.api_key_enc == api_key_enc
        )
        marked = await self._session.scalar(
            update(HevyConnection)
            .where(
                HevyConnection.user_id == self._user_id,
                HevyConnection.status == HevyStatus.ACTIVE.value,
                key_unchanged,
            )
            .values(status=HevyStatus.INVALID.value, last_error=KEY_REFUSED)
            .returning(HevyConnection.user_id)
        )
        return marked is not None


async def user_for_webhook_secret(session: AsyncSession, secret_hash: bytes) -> int | None:
    """The user whose webhook secret has this SHA-256, while their connection is not being removed
    (P9.15). The one read of this module that is not scoped to a user: a delivery names its user
    by the secret alone, as a session token does. It answers the id and nothing else."""
    found: int | None = await session.scalar(
        select(HevyApiKey.user_id)
        .join(HevyConnection, HevyConnection.user_id == HevyApiKey.user_id)
        .where(
            HevyApiKey.webhook_secret_hash == secret_hash,
            HevyConnection.status != HevyStatus.DISCONNECTING.value,
        )
    )
    return found


def _violates(exc: IntegrityError, constraint: str) -> bool:
    """Whether the database refused the write for `constraint` (asyncpg names it)."""
    cause = exc.orig.__cause__ if exc.orig is not None else None
    return getattr(cause, "constraint_name", None) == constraint
