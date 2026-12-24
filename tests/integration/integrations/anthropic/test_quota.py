"""P9.7: the daily limit of the assistant's questions, moved beside the client (ADR 0036, ADR 0047).
`tests/integration/modules/chat/test_assistant_rate_limit.py` holds how it counts."""

from datetime import UTC, datetime

from redis.asyncio import Redis

from trainsync.integrations.anthropic.quota import Asker, DailyQuota

NOW = datetime(2026, 12, 16, 22, 30, tzinfo=UTC)  # 2026-12-17 in Istanbul
ASKER = Asker(7, "Europe/Istanbul")


async def test_the_assistant_s_key_is_the_one_it_had_and_expires(redis: Redis) -> None:
    await DailyQuota(redis, 3, lambda: NOW).allow(ASKER)
    keys = [key async for key in redis.scan_iter("*")]
    assert keys == [b"assistant:daily:7:20261217"]
    assert 47 * 3600 < await redis.ttl(keys[0]) <= 48 * 3600


async def test_two_limits_of_one_user_do_not_count_together(redis: Redis) -> None:
    questions = DailyQuota(redis, 1, lambda: NOW)
    drafts = DailyQuota(redis, 2, lambda: NOW, key="drafts")
    assert [await questions.allow(ASKER) for _ in range(2)] == [True, False]
    assert [await drafts.allow(ASKER) for _ in range(3)] == [True, True, False]
    assert await drafts.allow(Asker(8, "Europe/Istanbul"))
