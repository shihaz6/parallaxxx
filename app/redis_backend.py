"""Redis versions of the TTL cache and the sliding-window rate limiter.

Used only when `REDIS_URL` is set. Several server processes then share the same
caches and rate-limit counts. Without it, the in-memory classes in `app/agent/cache.py`
and `app/ratelimit.py` are used.

Values are stored with pickle, so only point `REDIS_URL` at a Redis server that
only this application can write to. Anyone who can write to it can run code in the app.
"""

import hashlib
import math
import pickle
import time
from collections.abc import Callable, Hashable
from typing import Any
from uuid import uuid4

from redis import Redis
from redis.exceptions import WatchError


class RedisTTLCache:
    """A cache with the same get/set interface as `TTLCache`, stored in Redis.

    Each entry expires after `ttl_seconds`, enforced by Redis. A TTL of 0 turns the cache
    off: `get` always misses and `set` stores nothing. `None` is never stored.
    `namespace` keeps different caches apart in one Redis database.
    """

    def __init__(self, client: Redis, ttl_seconds: float, namespace: str) -> None:
        self._client = client
        self._ttl = ttl_seconds
        self._namespace = namespace

    @property
    def enabled(self) -> bool:
        return self._ttl > 0

    def _redis_key(self, key: Hashable) -> str:
        digest = hashlib.sha256(repr(key).encode("utf-8")).hexdigest()
        return f"{self._namespace}:{digest}"

    def get(self, key: Hashable) -> Any | None:
        if not self.enabled:
            return None
        raw = self._client.get(self._redis_key(key))
        if raw is None:
            return None
        return pickle.loads(raw)

    def set(self, key: Hashable, value: Any) -> None:
        if not self.enabled or value is None:
            return
        self._client.set(self._redis_key(key), pickle.dumps(value), px=max(1, int(self._ttl * 1000)))


class RedisSlidingWindowLimiter:
    """Same contract as `SlidingWindowLimiter`, with hits kept in a Redis sorted set per key.

    `check` returns None when the request is allowed, or the seconds to wait otherwise.
    A limit of 0 or less means no limit. The check and the record run in one Redis
    transaction (WATCH/MULTI), so concurrent processes cannot both take the last slot.
    """

    def __init__(
        self,
        client: Redis,
        limit: int,
        window_seconds: float,
        namespace: str = "ratelimit",
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._client = client
        self._limit = limit
        self._window = window_seconds
        self._namespace = namespace
        self._clock = clock

    def check(self, key: str) -> float | None:
        if self._limit <= 0:
            return None
        zset = f"{self._namespace}:{key}"
        # Old hits are removed before the count, so the set never grows past the window.
        self._client.zremrangebyscore(zset, 0, self._clock() - self._window)
        with self._client.pipeline() as pipe:
            while True:
                try:
                    pipe.watch(zset)
                    now = self._clock()
                    count = pipe.zcard(zset)
                    if count >= self._limit:
                        pipe.unwatch()
                        oldest = self._client.zrange(zset, 0, 0, withscores=True)
                        if not oldest:
                            return self._window
                        return oldest[0][1] + self._window - now
                    pipe.multi()
                    pipe.zadd(zset, {f"{now!r}:{uuid4().hex}": now})
                    pipe.expire(zset, max(1, math.ceil(self._window)))
                    pipe.execute()
                    return None
                except WatchError:
                    # Another process changed the set between WATCH and EXEC. Try again.
                    continue
