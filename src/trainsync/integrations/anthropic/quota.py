"""How often a day a user may have the model asked, counted in Redis (ADR 0036, ADR 0047)."""

from dataclasses import dataclass
from zoneinfo import ZoneInfo

from redis.asyncio import Redis

from trainsync.core.clock import Clock

# A day key outlives its day in every time zone.
DAILY_KEY_TTL_S = 2 * 24 * 3600
# The bot's questions (`modules/chat`).
ASSISTANT_KEY = "assistant:daily"


@dataclass(frozen=True, slots=True)
class Asker:
    """Who asks: the daily limit counts per user and local day; the owner is exempt."""

    user_id: int
    timezone: str
    unlimited: bool = False


class DailyQuota:
    """`limit` requests per user per local day (the owner pays for the key). What is counted under
    another `key` has a limit of its own."""

    def __init__(self, redis: Redis, limit: int, clock: Clock, key: str = ASSISTANT_KEY) -> None:
        self._redis = redis
        self._limit = limit
        self._clock = clock
        self._key = key

    async def allow(self, asker: Asker) -> bool:
        if asker.unlimited:
            return True
        day = self._clock().astimezone(ZoneInfo(asker.timezone)).date()
        key = f"{self._key}:{asker.user_id}:{day:%Y%m%d}"
        count = int(await self._redis.incr(key))
        if count == 1:
            await self._redis.expire(key, DAILY_KEY_TTL_S)
        return count <= self._limit
