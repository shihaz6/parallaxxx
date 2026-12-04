"""In-memory caches for search results, page text and model replies.

Entries expire after a fixed time and the least recently used entry is dropped
when the cache is full. Caches live in process memory, like the job store, so
they are lost on restart.
"""

import time
from collections import OrderedDict
from collections.abc import Callable, Hashable
from typing import Generic, TypeVar

from app.schemas import Source

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")


class TTLCache(Generic[K, V]):
    """A least-recently-used cache whose entries expire after `ttl_seconds`.

    A TTL of 0 turns the cache off: `get` always misses and `set` stores nothing.
    `None` is never a valid stored value, because `get` uses it to mean a miss.
    """

    def __init__(
        self,
        ttl_seconds: float,
        max_entries: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._clock = clock
        self._entries: OrderedDict[K, tuple[float, V]] = OrderedDict()

    @property
    def enabled(self) -> bool:
        return self._ttl > 0 and self._max_entries > 0

    def get(self, key: K) -> V | None:
        if not self.enabled:
            return None
        entry = self._entries.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if self._clock() >= expires_at:
            del self._entries[key]
            return None
        self._entries.move_to_end(key)
        return value

    def set(self, key: K, value: V) -> None:
        if not self.enabled or value is None:
            return
        self._entries[key] = (self._clock() + self._ttl, value)
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def __len__(self) -> int:
        return len(self._entries)


class CachingSearch:
    """Wraps a search provider so a repeated query reuses earlier results.

    Queries are compared ignoring case and surrounding spaces. Empty results are
    not cached, so a search that came back empty is tried again next time.
    """

    def __init__(
        self,
        inner,
        cache: TTLCache[tuple[str, str, int], list[Source]],
        provider_name: str,
    ) -> None:
        self._inner = inner
        self._cache = cache
        self._provider_name = provider_name

    async def search(self, query: str, max_results: int) -> list[Source]:
        key = (self._provider_name, query.strip().lower(), max_results)
        cached = self._cache.get(key)
        if cached is not None:
            return list(cached)
        results = await self._inner.search(query, max_results)
        if results:
            self._cache.set(key, list(results))
        return results

    async def search_media(self, query: str, max_results: int):
        """Media results are not cached, and providers without media search return none."""
        search_media = getattr(self._inner, "search_media", None)
        if search_media is None:
            return []
        return await search_media(query, max_results)
