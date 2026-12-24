"""How often a chat may ask the assistant per hour. The limit per user and local day is
`integrations/anthropic/quota.py`."""

from typing import Protocol

from redis.asyncio import Redis

from trainsync.core.clock import Clock

SECONDS_PER_HOUR = 3600


class RateLimiter(Protocol):
    async def allow(self, chat_id: int) -> bool: ...


class RedisRateLimiter:
    """Fixed one-hour windows per chat: `INCR` a key that expires with its window."""

    def __init__(self, redis: Redis, limit_per_hour: int, clock: Clock) -> None:
        self._redis = redis
        self._limit = limit_per_hour
        self._clock = clock

    async def allow(self, chat_id: int) -> bool:
        window = int(self._clock().timestamp()) // SECONDS_PER_HOUR
        key = f"assistant:quota:{chat_id}:{window}"
        count = int(await self._redis.incr(key))
        if count == 1:
            await self._redis.expire(key, SECONDS_PER_HOUR)
        return count <= self._limit
