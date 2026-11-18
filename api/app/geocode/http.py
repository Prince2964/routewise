"""HTTP plumbing shared by the providers: retries with backoff, a rate limiter shared by all
workers (Redis), and errors that never contain API keys."""

from __future__ import annotations

import asyncio
import random
import re
import time
from collections.abc import Awaitable, Callable

import httpx
from redis.asyncio import Redis

from app.log import get_logger

log = get_logger(__name__)

RETRY_STATUSES = {429, 500, 502, 503, 504}
_SECRET_PARAMS = re.compile(r"(?i)((?:key|api_key|access_token|client_secret|token)=)[^&\s]+")


class GeocoderUnavailable(RuntimeError):
    """The provider can't be used right now (bad key, quota exhausted, outage). The importer
    stops calling it for the rest of the job and falls back to pincode centroids."""


class RetryableError(RuntimeError):
    """A temporary failure worth retrying (rate limited, 5xx, timeout)."""


def redact(text: str) -> str:
    """Remove keys and tokens from URLs and messages before logging or raising."""
    return _SECRET_PARAMS.sub(r"\1***", text)


async def with_retries(
    call: Callable[[], Awaitable[httpx.Response]],
    *,
    provider: str,
    attempts: int = 4,
    base_delay_s: float = 0.5,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> httpx.Response:
    """Run `call`, retrying timeouts, 429 and 5xx with exponential backoff (and jitter)."""
    for attempt in range(1, attempts + 1):
        try:
            res = await call()
            if res.status_code not in RETRY_STATUSES:
                return res
            reason = f"HTTP {res.status_code}"
            retry_after = res.headers.get("retry-after")
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            reason, retry_after = type(exc).__name__, None
        if attempt == attempts:
            raise GeocoderUnavailable(f"{provider}: gave up after {attempts} tries ({reason})")
        delay = base_delay_s * 2 ** (attempt - 1) * (1 + random.random() / 2)
        if retry_after and retry_after.isdigit():
            delay = max(delay, float(retry_after))
        log.warning("geocoder retry", provider=provider, reason=reason, attempt=attempt)
        await sleep(min(delay, 30))
    raise AssertionError("unreachable")


class RateLimiter:
    """At most `rps` calls per second per provider, across every worker process: a counter per
    one-second window in Redis. Callers over the limit wait for the next window."""

    def __init__(self, redis: Redis, key: str, rps: float) -> None:
        self.redis = redis
        self.key = key
        # Below 1/s (e.g. 0.5): one call per 1/rps seconds.
        self.window_s = max(1.0, 1 / rps)
        self.limit = max(1, int(rps * self.window_s))

    async def wait(self) -> None:
        while True:
            window = int(time.time() / self.window_s)
            k = f"{self.key}:{window}"
            n = await self.redis.incr(k)
            if n == 1:
                await self.redis.expire(k, int(self.window_s) + 2)
            if n <= self.limit:
                return
            await asyncio.sleep((window + 1) * self.window_s - time.time() + 0.01)


class LocalRateLimiter:
    """The same limit within one process (scripts like the bake-off, which have no Redis)."""

    def __init__(self, rps: float) -> None:
        self.interval = 1 / rps
        self._next = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            if now < self._next:
                await asyncio.sleep(self._next - now)
            self._next = max(now, self._next) + self.interval
