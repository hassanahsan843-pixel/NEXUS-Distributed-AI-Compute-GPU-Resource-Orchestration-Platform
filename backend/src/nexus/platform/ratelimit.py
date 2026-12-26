"""Rate limits in Redis, or inside this process while Redis is away (ADR-0020)."""

import hashlib
import logging
import math
import time
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

from nexus.platform.errors import RateLimited

log = logging.getLogger(__name__)
PAUSE = 5.0  # seconds without Redis after an error, so that not every request waits for it
MOST = 10_000  # callers remembered inside the process


@dataclass(frozen=True, slots=True)
class Limit:
    name: str
    per_minute: int
    alone: int | None = None  # per minute and process while Redis is away; default: the same
    burst: int | None = None  # at most this many at once; default: a whole minute

    def ahead(self, per_minute: int) -> float:
        """How far requests may be paid in advance, in milliseconds."""
        return 60_000 * min(self.burst or per_minute, per_minute) / per_minute


# One number per caller: the time until which its requests are paid for. Each request adds one interval, and
# the sum may reach as far ahead as the burst allows, by default one minute. The clock is that of Redis, so
# all processes agree.
_SCRIPT = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
local interval = tonumber(ARGV[1])
local paid = math.max(tonumber(redis.call('GET', KEYS[1]) or '0'), now) + interval
local wait = paid - tonumber(ARGV[2]) - now
if wait > 0 then return math.ceil(wait) end
redis.call('SET', KEYS[1], math.ceil(paid), 'PX', math.ceil(paid - now))
return 0
"""


def connect(url: str) -> Redis:
    return Redis.from_url(url, socket_timeout=0.3, socket_connect_timeout=0.3, retry=Retry(NoBackoff(), 0))


class RateLimiter:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis
        self._script = redis.register_script(_SCRIPT)
        self._paid: dict[str, float] = {}
        self._pause_until = 0.0

    async def check(self, limit: Limit, caller: str) -> None:
        # Hashed, so that no email address is stored in Redis.
        key = f"nexus:rate:{limit.name}:{hashlib.sha256(caller.encode()).hexdigest()[:32]}"
        wait: float | None = None
        if time.monotonic() >= self._pause_until:
            try:
                wait = float(
                    await self._script(
                        keys=[key], args=[60_000 / limit.per_minute, limit.ahead(limit.per_minute)]
                    )
                )
            except (RedisError, OSError, TimeoutError) as error:
                self._pause_until = time.monotonic() + PAUSE
                log.warning("Redis is away, limits apply per process", extra={"error": type(error).__name__})
        if wait is None:
            per_minute = limit.alone or limit.per_minute
            wait = self._alone(key, per_minute, limit.ahead(per_minute))
        if wait > 0:
            raise RateLimited(math.ceil(wait / 1000))

    def _alone(self, key: str, per_minute: int, ahead: float) -> float:
        now = time.monotonic() * 1000
        if key not in self._paid and len(self._paid) >= MOST:
            self._paid = {k: v for k, v in self._paid.items() if v > now}
            if len(self._paid) >= MOST:
                return 60_000
        paid = max(self._paid.get(key, 0), now) + 60_000 / per_minute
        if paid - ahead > now:
            return paid - ahead - now
        self._paid[key] = paid
        return 0

    async def close(self) -> None:
        await self._redis.aclose()
