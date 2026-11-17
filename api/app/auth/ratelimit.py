"""Fixed-window rate limits and cooldowns in Redis."""

from __future__ import annotations

from dataclasses import dataclass

from redis.asyncio import Redis


@dataclass(frozen=True)
class Limit:
    allowed: bool
    retry_after_s: int = 0


class RateLimiter:
    def __init__(self, redis: Redis, prefix: str) -> None:
        self.redis = redis
        self.prefix = prefix

    def _key(self, key: str) -> str:
        return f"{self.prefix}rl:{key}"

    async def hit(self, key: str, limit: int, window_s: int) -> Limit:
        """Count one event; allowed while the count in the current window is <= limit."""
        k = self._key(key)
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.incr(k)
            pipe.expire(k, window_s, nx=True)
            pipe.ttl(k)
            count, _, ttl = await pipe.execute()
        if count <= limit:
            return Limit(True)
        return Limit(False, max(1, ttl))

    async def check(self, key: str, limit: int) -> Limit:
        """Is the key already over `limit`? Doesn't count anything."""
        k = self._key(key)
        count = int(await self.redis.get(k) or 0)
        if count < limit:
            return Limit(True)
        return Limit(False, max(1, await self.redis.ttl(k)))

    async def cooldown(self, key: str, seconds: int) -> Limit:
        """Allowed at most once per `seconds`."""
        if seconds <= 0:
            return Limit(True)
        k = self._key(f"cd:{key}")
        if await self.redis.set(k, 1, ex=seconds, nx=True):
            return Limit(True)
        return Limit(False, max(1, await self.redis.ttl(k)))

    async def clear(self, key: str) -> None:
        await self.redis.delete(self._key(key))
