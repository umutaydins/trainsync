"""The imports of an Apple Health export (P9.3, ADR 0050; ADR 0035: every write is the user's).

Part 0 holds the one read that is not scoped to a user: an upload's request names its import by
its token alone.
"""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trainsync.modules.apple_health.models import HealthImport
from trainsync.modules.auth.models import User


async def import_for_token(
    session: AsyncSession, token_hash: bytes, import_id: int, now: datetime
) -> HealthImport | None:
    """The import `import_id` if its token has this SHA-256, its upload has not run out and its
    account is not marked deleted. An import that has ended has no token, so it is never found."""
    found: HealthImport | None = await session.scalar(
        select(HealthImport)
        .join(User, User.id == HealthImport.user_id)
        .where(
            HealthImport.token_hash == token_hash,
            HealthImport.id == import_id,
            HealthImport.expires_at > now,
            User.deleted_at.is_(None),
        )
    )
    return found
