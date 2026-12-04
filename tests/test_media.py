"""Tests for image and video results: parsed from search, shown on the job, and never sent to a model."""

import asyncio

import httpx

from app.agent.cache import CachingSearch, TTLCache
from app.agent.runner import ResearchRunner
from app.agent.search import SearXNGSearch
from app.schemas import JobStatus, MediaItem, ResearchJob, Source
from tests.conftest import FakeLLM, FakeSearch

IMAGE_URL = "https://pics.example/vector-filter.html"
VIDEO_URL = "https://www.youtube.com/watch?v=g8S15TRVaDg"


def searx_handler(request: httpx.Request) -> httpx.Response:
    category = request.url.params["categories"]
    if category == "images":
        return httpx.Response(
            200,
            json={
                "results": [
                    {"title": "Filter diagram", "url": IMAGE_URL, "img_src": "https://pics.example/full.png",
                     "thumbnail_src": "https://pics.example/thumb.png", "engine": "bing images"},
                    {"title": "Duplicate", "url": IMAGE_URL, "img_src": "https://pics.example/other.png"},
                ]
            },
        )
    return httpx.Response(
        200,
        json={"results": [{"title": "Filtering talk", "url": VIDEO_URL,
                           "thumbnail": "https://img.example/video.jpg", "engine": "brave.videos"}]},
    )


def test_searxng_returns_image_and_video_items_without_duplicates():
    provider = SearXNGSearch(
        base_url="http://searx.test",
        client=httpx.AsyncClient(transport=httpx.MockTransport(searx_handler)),
    )

    items = asyncio.run(provider.search_media("vector filtering", max_results=5))

    assert [(item.kind, item.url) for item in items] == [("image", IMAGE_URL), ("video", VIDEO_URL)]
    assert items[0].thumbnail_url == "https://pics.example/thumb.png"
    assert items[1].thumbnail_url == "https://img.example/video.jpg"
    assert items[1].engine == "brave.videos"


class MediaSearch(FakeSearch):
    async def search_media(self, query, max_results):
        return [
            MediaItem(kind="image", title="Diagram", url=IMAGE_URL, thumbnail_url="https://pics.example/t.png"),
            MediaItem(kind="video", title="Talk", url=VIDEO_URL),
        ]


class FailingMediaSearch(FakeSearch):
    async def search_media(self, query, max_results):
        raise RuntimeError("media search down")


def run_job(store, search, max_media_results: int = 10):
    llm = FakeLLM(queries=["filter query"])
    search.results = {"filter query": [Source(title="Article", url="https://a.example", snippet="text")]}
    runner = ResearchRunner(
        store=store,
        search=search,
        llm=llm,
        max_search_queries=4,
        max_results_per_query=5,
        max_research_rounds=1,
        page_cache=TTLCache(ttl_seconds=0, max_entries=0),
        max_media_results=max_media_results,
    )
    job = store.create("how do filters work")
    result = asyncio.run(runner.run(job.id))
    return result, llm


def test_media_is_stored_on_the_job(store):
    result, _ = run_job(store, MediaSearch())

    assert result.status == JobStatus.COMPLETED
    assert [item.kind for item in result.media] == ["image", "video"]


def test_media_never_reaches_the_writer_or_the_other_models(store):
    result, llm = run_job(store, MediaSearch())

    sent_urls = {source.url for source in llm.written_with}
    assert IMAGE_URL not in sent_urls and VIDEO_URL not in sent_urls
    assert sent_urls == {"https://a.example"}


def test_failed_media_search_leaves_the_job_completed_with_no_media(store):
    result, _ = run_job(store, FailingMediaSearch())

    assert result.status == JobStatus.COMPLETED
    assert result.media == []


def test_media_is_skipped_when_the_limit_is_zero(store):
    result, _ = run_job(store, MediaSearch(), max_media_results=0)

    assert result.media == []


def test_cache_wrapper_passes_media_search_through():
    wrapped = CachingSearch(MediaSearch(), TTLCache(ttl_seconds=100, max_entries=5), provider_name="searxng")

    items = asyncio.run(wrapped.search_media("q", 5))

    assert [item.kind for item in items] == ["image", "video"]


def test_job_output_includes_media_field():
    job = ResearchJob(
        id="x", query="q", status=JobStatus.COMPLETED,
        created_at="2026-01-01T00:00:00Z", updated_at="2026-01-01T00:00:00Z",
        media=[MediaItem(kind="image", url=IMAGE_URL)],
    )

    assert job.model_dump(mode="json")["media"][0]["url"] == IMAGE_URL
