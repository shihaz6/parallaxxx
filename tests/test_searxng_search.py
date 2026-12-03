"""Tests for the SearXNG provider, using an httpx mock transport (no network)."""

import asyncio

import httpx
import pytest

from app.agent.search import SearchError, SearXNGSearch


def make_provider(handler, base_url: str = "http://searx.local") -> SearXNGSearch:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return SearXNGSearch(base_url=base_url, client=client)


def test_builds_search_request_and_maps_results():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(
            200,
            json={
                "results": [
                    {"title": "Alpha", "url": "https://a.example", "content": "first"},
                    {"title": "", "url": "https://b.example", "content": None},
                    {"title": "No url", "content": "dropped"},
                ]
            },
        )

    sources = asyncio.run(make_provider(handler).search("vector search", max_results=5))

    assert seen["url"] == "http://searx.local/search?q=vector+search&format=json"
    assert [s.url for s in sources] == ["https://a.example", "https://b.example"]
    assert sources[0].title == "Alpha"
    assert sources[0].snippet == "first"
    # Missing title falls back to the URL, missing content to an empty snippet.
    assert sources[1].title == "https://b.example"
    assert sources[1].snippet == ""


def test_respects_max_results():
    results = [{"title": f"T{i}", "url": f"https://{i}.example"} for i in range(10)]

    sources = asyncio.run(
        make_provider(lambda r: httpx.Response(200, json={"results": results})).search(
            "q", max_results=3
        )
    )

    assert len(sources) == 3


def test_trailing_slash_in_base_url_is_handled():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"results": []})

    asyncio.run(make_provider(handler, base_url="http://searx.local/").search("q", 5))

    assert seen["url"] == "http://searx.local/search?q=q&format=json"


def test_http_error_raises_search_error():
    provider = make_provider(lambda r: httpx.Response(500))

    with pytest.raises(SearchError, match="SearXNG search failed"):
        asyncio.run(provider.search("q", 5))


def test_html_response_explains_json_must_be_enabled():
    provider = make_provider(
        lambda r: httpx.Response(200, text="<html>not json</html>", headers={"content-type": "text/html"})
    )

    with pytest.raises(SearchError, match="enable 'json'"):
        asyncio.run(provider.search("q", 5))


def test_missing_base_url_is_rejected():
    with pytest.raises(SearchError, match="SEARXNG_URL is not set"):
        SearXNGSearch(base_url="")
