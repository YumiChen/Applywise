"""Fixed-window rate limiting backed by Redis."""

from dataclasses import dataclass

from redis.asyncio import Redis


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    retry_after_s: int


async def hit(redis: Redis, key: str, limit: int, window_s: int) -> RateLimitResult:
    full_key = f"ratelimit:{key}"
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(full_key)
        pipe.expire(full_key, window_s, nx=True)
        pipe.ttl(full_key)
        count, _, ttl = await pipe.execute()
    if count > limit:
        return RateLimitResult(allowed=False, retry_after_s=max(int(ttl), 1))
    return RateLimitResult(allowed=True, retry_after_s=0)
