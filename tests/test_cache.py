"""Tests for the TTL cache and for reuse in search, page fetching and model replies."""

import asyncio
import json

import httpx

from app.agent.cache import CachingSearch, TTLCache
from app.agent.chat import ChatBackend
from app.agent.runner import ResearchRunner
from app.schemas import JobStatus, Source
from tests.conftest import FakeLLM, FakeSearch


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def run(coro):
    return asyncio.run(coro)


def test_entries_expire_after_the_ttl():
    clock = Clock()
    cache: TTLCache[str, str] = TTLCache(ttl_seconds=10, max_entries=5, clock=clock)
    cache.set("k", "v")

    clock.now = 9.9
    assert cache.get("k") == "v"
    clock.now = 10.0
    assert cache.get("k") is None


def test_least_recently_used_entry_is_dropped_when_full():
    cache: TTLCache[str, str] = TTLCache(ttl_seconds=100, max_entries=2)
    cache.set("a", "1")
    cache.set("b", "2")
    cache.get("a")  # "a" is now the most recently used
    cache.set("c", "3")

    assert cache.get("b") is None
    assert cache.get("a") == "1"
    assert cache.get("c") == "3"


def test_ttl_of_zero_disables_the_cache():
    cache: TTLCache[str, str] = TTLCache(ttl_seconds=0, max_entries=5)
    cache.set("k", "v")

    assert cache.enabled is False
    assert cache.get("k") is None


def test_none_is_never_stored():
    cache: TTLCache[str, object] = TTLCache(ttl_seconds=100, max_entries=5)
    cache.set("k", None)

    assert len(cache) == 0


def test_repeated_search_reuses_results_ignoring_case_and_spaces():
    inner = FakeSearch(results={"vector search": [Source(title="A", url="https://a.example", snippet="s")]})
    search = CachingSearch(inner, TTLCache(ttl_seconds=100, max_entries=5), provider_name="searxng")

    first = run(search.search("vector search", 5))
    second = run(search.search("  Vector Search ", 5))

    assert [s.url for s in first] == [s.url for s in second] == ["https://a.example"]
    assert inner.calls == ["vector search"]


def test_search_cache_key_includes_the_result_count():
    inner = FakeSearch(results={"q": [Source(title="A", url="https://a.example", snippet="s")]})
    search = CachingSearch(inner, TTLCache(ttl_seconds=100, max_entries=5), provider_name="searxng")

    run(search.search("q", 5))
    run(search.search("q", 3))

    assert inner.calls == ["q", "q"]


def test_empty_search_results_are_not_cached():
    inner = FakeSearch(results={})
    search = CachingSearch(inner, TTLCache(ttl_seconds=100, max_entries=5), provider_name="searxng")

    run(search.search("nothing yet", 5))
    run(search.search("nothing yet", 5))

    assert inner.calls == ["nothing yet", "nothing yet"]


def test_identical_model_call_is_answered_from_cache():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": "reply"}}]})

    backend = ChatBackend(
        provider="groq",
        model="m",
        api_key="k",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        cache=TTLCache(ttl_seconds=100, max_entries=5),
    )

    assert run(backend.complete("sys", "same prompt", 100)) == "reply"
    assert run(backend.complete("sys", "same prompt", 100)) == "reply"
    assert calls["n"] == 1

    run(backend.complete("sys", "a different prompt", 100))
    assert calls["n"] == 2


class FakePageFetcher:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def fetch_many(self, urls: list[str]) -> dict[str, str | None]:
        self.calls.append(list(urls))
        body = "Readable page text about the question. " * 10
        return {url: f"<html><body><article>{body}</article></body></html>" for url in urls}


def test_pages_read_by_one_job_are_not_fetched_again_by_the_next(store):
    fetcher = FakePageFetcher()
    search = FakeSearch(results={"query one": [Source(title="A", url="https://a.example", snippet="s")]})
    runner = ResearchRunner(
        store=store,
        search=search,
        llm=FakeLLM(queries=["query one"]),
        max_search_queries=4,
        max_results_per_query=5,
        max_research_rounds=1,
        page_fetcher=fetcher,
        page_cache=TTLCache(ttl_seconds=100, max_entries=50),
    )

    first = store.create("first question")
    second = store.create("second question")
    run(runner.run(first.id))
    result = run(runner.run(second.id))

    assert result.status == JobStatus.COMPLETED
    assert fetcher.calls == [["https://a.example"]]
    assert "Readable page text" in result.sources[0].content
