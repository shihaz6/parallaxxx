"""Tests for the Redis cache and rate limiter, run against fakeredis (no Redis server is used)."""

import asyncio
import time
from types import SimpleNamespace

import fakeredis
import pytest

import app.dependencies as deps
from app.agent.cache import CachingSearch
from app.redis_backend import RedisSlidingWindowLimiter, RedisTTLCache
from app.schemas import Source


@pytest.fixture
def redis_client():
    return fakeredis.FakeRedis(server=fakeredis.FakeServer())


class Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def test_value_set_through_redis_cache_is_read_back(redis_client):
    cache = RedisTTLCache(redis_client, ttl_seconds=100, namespace="search")
    key = ("searxng", "parallax news", 5)
    sources = [Source(title="A", url="https://a.example", snippet="alpha", content="full text")]

    cache.set(key, sources)

    restored = cache.get(key)
    assert restored == sources
    assert restored[0].content == "full text"
    assert cache.get(("searxng", "other query", 5)) is None


def test_none_is_never_stored(redis_client):
    cache = RedisTTLCache(redis_client, ttl_seconds=100, namespace="page")

    cache.set("https://a.example", None)

    assert cache.get("https://a.example") is None
    assert redis_client.keys("page:*") == []


def test_redis_cache_entries_expire_after_ttl(redis_client):
    cache = RedisTTLCache(redis_client, ttl_seconds=0.05, namespace="llm")
    cache.set("reply", "text")

    assert cache.get("reply") == "text"
    time.sleep(0.15)
    assert cache.get("reply") is None


def test_redis_cache_sets_expiry_equal_to_ttl(redis_client):
    cache = RedisTTLCache(redis_client, ttl_seconds=120, namespace="embedding")
    cache.set("key", [0.1, 0.2])

    (redis_key,) = redis_client.keys("embedding:*")
    remaining_ms = redis_client.pttl(redis_key)
    assert 0 < remaining_ms <= 120_000


def test_redis_cache_with_ttl_zero_is_disabled(redis_client):
    cache = RedisTTLCache(redis_client, ttl_seconds=0, namespace="search")

    cache.set("key", "value")

    assert cache.enabled is False
    assert cache.get("key") is None
    assert redis_client.keys("*") == []


def test_redis_cache_namespaces_do_not_collide(redis_client):
    search = RedisTTLCache(redis_client, ttl_seconds=100, namespace="search")
    page = RedisTTLCache(redis_client, ttl_seconds=100, namespace="page")

    search.set("same", "search value")

    assert page.get("same") is None
    assert search.get("same") == "search value"


def test_caching_search_works_with_the_redis_cache(redis_client):
    class CountingSearch:
        calls = 0

        async def search(self, query, max_results):
            CountingSearch.calls += 1
            return [Source(title="A", url="https://a.example", snippet="s")]

    cache = RedisTTLCache(redis_client, ttl_seconds=100, namespace="search")
    search = CachingSearch(CountingSearch(), cache, provider_name="searxng")

    asyncio.run(search.search("Query", 5))
    asyncio.run(search.search("  query  ", 5))

    assert CountingSearch.calls == 1


def test_redis_limiter_enforces_the_limit(redis_client):
    clock = Clock()
    limiter = RedisSlidingWindowLimiter(redis_client, limit=2, window_seconds=60, clock=clock)

    assert limiter.check("1.2.3.4") is None
    assert limiter.check("1.2.3.4") is None
    wait = limiter.check("1.2.3.4")

    assert wait is not None
    assert wait == pytest.approx(60)


def test_redis_limiter_reports_seconds_until_the_oldest_hit_expires(redis_client):
    clock = Clock()
    limiter = RedisSlidingWindowLimiter(redis_client, limit=1, window_seconds=60, clock=clock)
    limiter.check("client")
    clock.now += 45

    assert limiter.check("client") == pytest.approx(15)


def test_redis_limiter_allows_again_after_the_window(redis_client):
    clock = Clock()
    limiter = RedisSlidingWindowLimiter(redis_client, limit=1, window_seconds=60, clock=clock)
    assert limiter.check("client") is None
    assert limiter.check("client") is not None

    clock.now += 61

    assert limiter.check("client") is None


def test_redis_limiter_keys_are_independent(redis_client):
    clock = Clock()
    limiter = RedisSlidingWindowLimiter(redis_client, limit=1, window_seconds=60, clock=clock)

    assert limiter.check("a") is None
    assert limiter.check("b") is None
    assert limiter.check("a") is not None


def test_redis_limiter_limit_zero_means_no_limit(redis_client):
    limiter = RedisSlidingWindowLimiter(redis_client, limit=0, window_seconds=60, clock=Clock())

    for _ in range(20):
        assert limiter.check("client") is None


def test_redis_url_switches_dependencies_to_redis(monkeypatch):
    settings = SimpleNamespace(
        redis_url="redis://example.invalid:6379/0",
        cache_ttl_seconds=100,
        cache_max_entries=5,
        rate_limit_requests=3,
        rate_limit_window_seconds=60,
    )
    fake = fakeredis.FakeRedis(server=fakeredis.FakeServer())
    monkeypatch.setattr(deps, "get_settings", lambda: settings)
    monkeypatch.setattr(deps, "get_redis_client", lambda: fake)

    search_cache = deps.get_search_cache.__wrapped__()
    limiter = deps.get_rate_limiter.__wrapped__()

    assert isinstance(search_cache, RedisTTLCache)
    assert isinstance(limiter, RedisSlidingWindowLimiter)


def test_without_redis_url_dependencies_stay_in_memory(monkeypatch):
    from app.agent.cache import TTLCache
    from app.ratelimit import SlidingWindowLimiter

    settings = SimpleNamespace(
        redis_url="",
        cache_ttl_seconds=100,
        cache_max_entries=5,
        rate_limit_requests=3,
        rate_limit_window_seconds=60,
    )
    monkeypatch.setattr(deps, "get_settings", lambda: settings)

    assert isinstance(deps.get_search_cache.__wrapped__(), TTLCache)
    assert isinstance(deps.get_rate_limiter.__wrapped__(), SlidingWindowLimiter)
