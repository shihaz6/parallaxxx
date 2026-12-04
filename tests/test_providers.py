"""Tests for search provider request shapes and error handling, the YouTube caption lookup, and the job store."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from app.agent import youtube
from app.agent.search import (
    GOOGLE_CSE_MAX_NUM,
    GoogleCSESearch,
    SearchError,
    SearXNGSearch,
    TavilySearch,
)
from app.schemas import JobStatus
from app.store import JobStore


def mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# --- SearXNG -----------------------------------------------------------------


def test_searxng_requires_a_base_url():
    with pytest.raises(SearchError):
        SearXNGSearch(base_url="")


def test_searxng_turns_results_into_sources_and_skips_items_without_url():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "results": [
                    {"title": "A", "url": "https://a.example", "content": "snippet a"},
                    {"title": "No url", "content": "dropped"},
                ]
            },
        )

    provider = SearXNGSearch(base_url="http://searx.test/", client=mock_client(handler))
    sources = asyncio.run(provider.search("q", 5))

    assert [s.url for s in sources] == ["https://a.example"]
    assert sources[0].snippet == "snippet a"


def test_searxng_http_error_raises_search_error():
    provider = SearXNGSearch(base_url="http://searx.test", client=mock_client(lambda r: httpx.Response(500)))

    with pytest.raises(SearchError):
        asyncio.run(provider.search("q", 5))


def test_searxng_non_json_response_explains_the_fix():
    provider = SearXNGSearch(
        base_url="http://searx.test",
        client=mock_client(lambda r: httpx.Response(200, text="<html>not json</html>")),
    )

    with pytest.raises(SearchError, match="json"):
        asyncio.run(provider.search("q", 5))


def test_searxng_media_failure_raises_search_error():
    provider = SearXNGSearch(base_url="http://searx.test", client=mock_client(lambda r: httpx.Response(404)))

    with pytest.raises(SearchError):
        asyncio.run(provider.search_media("q", 5))


# --- Google Programmable Search -------------------------------------------------


def test_google_cse_requires_key_and_engine_id():
    with pytest.raises(SearchError):
        GoogleCSESearch(api_key="", engine_id="cx")
    with pytest.raises(SearchError):
        GoogleCSESearch(api_key="key", engine_id="")


def test_google_cse_caps_the_number_of_results_it_asks_for():
    seen = {}

    def handler(request):
        seen["num"] = request.url.params["num"]
        return httpx.Response(200, json={"items": []})

    provider = GoogleCSESearch(api_key="key", engine_id="cx", client=mock_client(handler))
    asyncio.run(provider.search("q", max_results=50))

    assert seen["num"] == str(GOOGLE_CSE_MAX_NUM)


def test_google_cse_skips_items_without_a_link_and_keeps_title_fallback():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "items": [
                    {"link": "https://a.example", "snippet": "text"},
                    {"title": "Missing link"},
                ]
            },
        )

    provider = GoogleCSESearch(api_key="key", engine_id="cx", client=mock_client(handler))
    sources = asyncio.run(provider.search("q", 5))

    assert [s.url for s in sources] == ["https://a.example"]
    assert sources[0].title == "https://a.example"


def test_google_cse_error_raises_search_error():
    provider = GoogleCSESearch(api_key="key", engine_id="cx", client=mock_client(lambda r: httpx.Response(403)))

    with pytest.raises(SearchError):
        asyncio.run(provider.search("q", 5))


# --- Tavily --------------------------------------------------------------------


def test_tavily_requires_a_key():
    with pytest.raises(SearchError):
        TavilySearch(api_key="")


def test_tavily_sends_bearer_auth_and_truncates_long_snippets():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json={"results": [{"url": "https://t.example", "content": "x" * 2000}]})

    provider = TavilySearch(api_key="secret", client=mock_client(handler))
    sources = asyncio.run(provider.search("q", 3))

    assert seen["auth"] == "Bearer secret"
    assert len(sources[0].snippet) == 1000


def test_tavily_error_raises_search_error():
    provider = TavilySearch(api_key="secret", client=mock_client(lambda r: httpx.Response(429)))

    with pytest.raises(SearchError):
        asyncio.run(provider.search("q", 3))


# --- YouTube caption lookup -----------------------------------------------------


class FakeTranscriptApi:
    def __init__(self, fetch_result=None, fetch_error=None, listed=None):
        self._fetch_result = fetch_result
        self._fetch_error = fetch_error
        self._listed = listed or []

    def fetch(self, video_id, languages=()):
        if self._fetch_error:
            raise self._fetch_error
        return self._fetch_result

    def list(self, video_id):
        return iter(self._listed)


def snippets(*texts):
    return SimpleNamespace(snippets=[SimpleNamespace(text=t) for t in texts])


def patch_api(monkeypatch, api):
    monkeypatch.setattr(youtube, "YouTubeTranscriptApi", lambda: api)


def test_transcript_joins_snippets_and_collapses_whitespace(monkeypatch):
    patch_api(monkeypatch, FakeTranscriptApi(fetch_result=snippets("First\nline", "  second   line ")))

    assert youtube.transcript_text("abc") == "First line second line"


def test_transcript_falls_back_to_the_first_available_language(monkeypatch):
    class Track:
        def fetch(self):
            return snippets("Hola a todos")

    patch_api(
        monkeypatch,
        FakeTranscriptApi(fetch_error=RuntimeError("no english"), listed=[Track()]),
    )

    assert youtube.transcript_text("abc") == "Hola a todos"


def test_transcript_is_none_when_no_captions_exist(monkeypatch):
    patch_api(monkeypatch, FakeTranscriptApi(fetch_error=RuntimeError("disabled"), listed=[]))

    assert youtube.transcript_text("abc") is None


def test_transcript_is_none_when_listing_also_fails(monkeypatch):
    class Broken(FakeTranscriptApi):
        def list(self, video_id):
            raise RuntimeError("video unavailable")

    patch_api(monkeypatch, Broken(fetch_error=RuntimeError("no english")))

    assert youtube.transcript_text("abc") is None


def test_transcript_is_none_for_blank_captions(monkeypatch):
    patch_api(monkeypatch, FakeTranscriptApi(fetch_result=snippets("   ", "\n")))

    assert youtube.transcript_text("abc") is None


# --- Job store ------------------------------------------------------------------


def test_store_creates_jobs_pending_with_unique_ids():
    store = JobStore()
    first = store.create("question one")
    second = store.create("question two")

    assert first.status == JobStatus.PENDING
    assert first.id != second.id
    assert store.get(first.id).query == "question one"


def test_store_update_changes_only_the_given_fields():
    store = JobStore()
    job = store.create("q")
    updated = store.update(job.id, status=JobStatus.RUNNING)

    assert updated.status == JobStatus.RUNNING
    assert updated.query == "q"


def test_store_get_unknown_job_returns_none():
    assert JobStore().get("missing") is None


def test_store_list_includes_every_job():
    store = JobStore()
    store.create("a")
    store.create("b")

    assert {job.query for job in store.list()} == {"a", "b"}
