"""How many requests an hour a user's phone may send (P9.2, ADR 0049), counted in Redis."""

from datetime import datetime

from redis.asyncio import Redis

from trainsync.modules.apple_health.schemas import REQUESTS_PER_HOUR

HOUR_S = 3600
KEY_PREFIX = "health:ingest"


async def seconds_to_wait(redis: Redis, user_id: int, now: datetime) -> int | None:
    """Counts a request of the user's at `now`. Above `REQUESTS_PER_HOUR` in this clock hour: the
    seconds until the next one, otherwise `None`. The key holds the user and not the token, so a
    new token gives no fresh hour."""
    second = int(now.timestamp())
    key = f"{KEY_PREFIX}:{user_id}:{second // HOUR_S}"
    count = int(await redis.incr(key))
    if count == 1:
        await redis.expire(key, HOUR_S)
    return HOUR_S - second % HOUR_S if count > REQUESTS_PER_HOUR else None
