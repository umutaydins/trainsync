"""Imports of an Apple Health export for tests (P9.3): a row written straight into the table, with
the token of its upload, while no route opens one yet."""

from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.security import new_token, token_hash
from trainsync.modules.apple_health.import_schemas import UPLOAD_HOURS, UPLOAD_PATH
from trainsync.modules.apple_health.models import (
    ENDED_STATES,
    OPEN_STATES,
    HealthImport,
    ImportFault,
    ImportState,
)

SIZE = 3 * 1024 * 1024


async def add_import(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: int,
    opened_at: datetime,
    state: ImportState = ImportState.UPLOADING,
) -> tuple[int, str]:
    """An import of `user_id`'s, opened at `opened_at`, as its state allows it to be: its id, and
    the header value of its token (made and never stored where its import has ended)."""
    token = new_token()
    whole = state in (ImportState.QUEUED, ImportState.READING, ImportState.DONE)
    row = HealthImport(
        user_id=user_id,
        state=state.value,
        token_hash=token_hash(token) if state in OPEN_STATES else None,
        size_bytes=SIZE,
        received_bytes=SIZE if whole else 0,
        created_at=opened_at,
        expires_at=opened_at + timedelta(hours=UPLOAD_HOURS),
        finished_at=opened_at + timedelta(minutes=5) if state in ENDED_STATES else None,
        error=ImportFault.DAMAGED.value if state is ImportState.FAILED else None,
    )
    async with sessionmaker.begin() as session:
        session.add(row)
        await session.flush()
        import_id = row.id
    return import_id, f"Bearer {token}"


def upload_path(import_id: int) -> str:
    return f"{UPLOAD_PATH}/{import_id}"


def piece_path(import_id: int, offset: int = 0) -> str:
    return f"{UPLOAD_PATH}/{import_id}/pieces/{offset}"
