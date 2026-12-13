"""The one way a job calls Hevy for a user (ADR 0040).

A job hands `HevyAccess.call` the request to make; the key is read here and decrypted only for
that request. A connection that is not `active` is never called, and a key Hevy refuses marks
only this user's connection `invalid`, which pauses this user's jobs until a new key is saved.
`PUT /v1/me/hevy` does not come through here: the key it checks is not stored yet.
"""

from collections.abc import Awaitable, Callable

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trainsync.core.crypto import TokenCipher
from trainsync.core.logging import get_logger
from trainsync.integrations.hevy.client import HevyClient
from trainsync.integrations.hevy.errors import HevyUnauthorized
from trainsync.modules.hevy.repository import HevyConnectionRepository

log = get_logger(__name__)


class HevyPausedError(Exception):
    """No call was made, or Hevy refused the key: Hevy is off, or the user's connection is
    missing, `invalid` or `disconnecting`. A job stops for this user; a new key resumes it."""


class HevyAccess:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        cipher: TokenCipher,
        hevy: HevyClient,
        *,
        enabled: bool,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._cipher = cipher
        self._hevy = hevy
        self._enabled = enabled

    async def call[T](
        self, user_id: int, request: Callable[[HevyClient, SecretStr], Awaitable[T]]
    ) -> T:
        """`request(client, key)` for the user, such as `lambda hevy, key: hevy.user_info(key)`.

        Raises `HevyPausedError` instead of calling, and after Hevy refused the key. Every other
        `HevyError` passes through: rate limits and the breaker are the job's to defer on."""
        if not self._enabled:
            raise HevyPausedError("hevy is off")
        async with self._sessionmaker() as session:
            ciphertext = await HevyConnectionRepository(session, user_id).active_key()
        if ciphertext is None:
            raise HevyPausedError("no active hevy connection")
        try:
            return await request(self._hevy, SecretStr(self._cipher.decrypt(ciphertext)))
        except HevyUnauthorized:
            async with self._sessionmaker.begin() as session:
                marked = await HevyConnectionRepository(session, user_id).mark_invalid(ciphertext)
            if marked:
                log.warning("hevy_key_rejected", user_id=user_id)
            raise HevyPausedError("hevy refused the key") from None
