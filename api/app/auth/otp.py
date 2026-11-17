"""One-time codes for phone login, stored in Redis.

Only an HMAC of the code is stored (keyed with the JWT secret, bound to the phone), with a TTL
and an attempt counter; the code is deleted after a successful check or too many wrong ones.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from redis.asyncio import Redis

from app.config import Settings

CODE_LENGTH = 6


def new_code() -> str:
    return f"{secrets.randbelow(10**CODE_LENGTH):0{CODE_LENGTH}d}"


class OtpStore:
    def __init__(self, redis: Redis, settings: Settings) -> None:
        self.redis = redis
        self.settings = settings

    def _key(self, phone: str) -> str:
        return f"{self.settings.redis_key_prefix}otp:{phone}"

    def _digest(self, phone: str, code: str) -> str:
        key = self.settings.jwt_secret.get_secret_value().encode()
        return hmac.new(key, f"{phone}:{code}".encode(), hashlib.sha256).hexdigest()

    async def save(self, phone: str, code: str) -> None:
        """Store a new code for the phone, replacing any earlier one."""
        key = self._key(phone)
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.delete(key)
            pipe.hset(key, mapping={"digest": self._digest(phone, code), "attempts": 0})
            pipe.expire(key, self.settings.otp_ttl_s)
            await pipe.execute()

    async def verify(self, phone: str, code: str) -> bool:
        key = self._key(phone)
        stored = await self.redis.hget(key, "digest")
        if stored is None:
            return False
        if hmac.compare_digest(stored.decode(), self._digest(phone, code)):
            await self.redis.delete(key)  # single use
            return True
        attempts = await self.redis.hincrby(key, "attempts", 1)
        if attempts >= self.settings.otp_max_attempts:
            await self.redis.delete(key)
        return False
