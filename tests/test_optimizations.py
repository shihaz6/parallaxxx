"""Tests for the cached embedder, the active job count, and parallel image and video search."""

import asyncio

import httpx

from app.agent.cache import TTLCache
from app.agent.embeddings import CachingEmbedder
from app.agent.search import SearXNGSearch
from app.schemas import JobStatus
from app.store import JobStore


class CountingEmbedder:
    def __init__(self):
        self.calls: list[tuple[list[str], str]] = []

    async def embed(self, texts, input_type):
        self.calls.append((list(texts), input_type))
        return [[float(len(text)), 1.0] for text in texts]


def test_repeated_text_is_embedded_once_across_calls():
    inner = CountingEmbedder()
    embedder = CachingEmbedder(inner, TTLCache(ttl_seconds=100, max_entries=50))

    asyncio.run(embedder.embed(["source a", "source b"], "document"))
    asyncio.run(embedder.embed(["source a", "source c"], "document"))

    sent = [text for texts, _ in inner.calls for text in texts]
    assert sent == ["source a", "source b", "source c"]


def test_same_text_under_different_input_types_is_not_shared():
    inner = CountingEmbedder()
    embedder = CachingEmbedder(inner, TTLCache(ttl_seconds=100, max_entries=50))

    asyncio.run(embedder.embed(["question"], "document"))
    asyncio.run(embedder.embed(["question"], "query"))

    assert [input_type for _, input_type in inner.calls] == ["document", "query"]


def test_duplicate_texts_in_one_request_are_sent_once_and_order_is_kept():
    inner = CountingEmbedder()
    embedder = CachingEmbedder(inner, TTLCache(ttl_seconds=100, max_entries=50))

    vectors = asyncio.run(embedder.embed(["aa", "b", "aa"], "document"))

    assert inner.calls == [(["aa", "b"], "document")]
    assert vectors == [[2.0, 1.0], [1.0, 1.0], [2.0, 1.0]]


def test_disabled_cache_still_returns_correct_vectors():
    inner = CountingEmbedder()
    embedder = CachingEmbedder(inner, TTLCache(ttl_seconds=0, max_entries=50))

    first = asyncio.run(embedder.embed(["abc"], "query"))
    second = asyncio.run(embedder.embed(["abc"], "query"))

    assert first == second == [[3.0, 1.0]]
    assert len(inner.calls) == 2


def test_count_active_counts_only_pending_and_running_jobs():
    store = JobStore()
    pending = store.create("a")
    running = store.create("b")
    store.create("c")
    store.update(running.id, status=JobStatus.RUNNING)
    store.update(pending.id, status=JobStatus.COMPLETED)

    assert store.count_active() == 2


def test_searxng_media_returns_images_then_videos_without_duplicates():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["categories"] == "images":
            return httpx.Response(200, json={"results": [
                {"title": "Img", "url": "https://shared.example"},
                {"title": "Img 2", "url": "https://img2.example"},
            ]})
        return httpx.Response(200, json={"results": [
            {"title": "Vid", "url": "https://shared.example"},
            {"title": "Vid 2", "url": "https://vid2.example"},
        ]})

    provider = SearXNGSearch(base_url="http://searx.test", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    items = asyncio.run(provider.search_media("q", max_results=5))

    assert [(item.kind, item.url) for item in items] == [
        ("image", "https://shared.example"),
        ("image", "https://img2.example"),
        ("video", "https://vid2.example"),
    ]
