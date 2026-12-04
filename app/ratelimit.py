"""A sliding-window rate limiter, keyed by client address.

Each key may make `limit` requests in any `window_seconds` span. The limiter
lives in process memory, so limits reset when the server restarts.
"""

import time
from collections import defaultdict, deque
from collections.abc import Callable


class SlidingWindowLimiter:
    def __init__(
        self,
        limit: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limit = limit
        self._window = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> float | None:
        """Record a request for `key`. Returns None if allowed, or the seconds to wait if not.

        A limit of 0 or less means no limit.
        """
        if self._limit <= 0:
            return None
        now = self._clock()
        hits = self._hits[key]
        while hits and now - hits[0] >= self._window:
            hits.popleft()
        if len(hits) >= self._limit:
            return hits[0] + self._window - now
        hits.append(now)
        return None
