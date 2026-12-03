"""Tests for the page fetcher, using an httpx mock transport (no network)."""

import asyncio

import httpx

from app.agent.fetcher import PageFetcher


def make_fetcher(handler, max_bytes: int = 2_000_000) -> PageFetcher:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True)
    return PageFetcher(client=client, max_bytes=max_bytes)


def html_response(body: str, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status,
        content=body.encode("utf-8"),
        headers={"content-type": "text/html; charset=utf-8"},
    )


def test_returns_html_for_successful_html_page():
    fetcher = make_fetcher(lambda r: html_response("<html><body>Hello</body></html>"))

    html = asyncio.run(fetcher.fetch("https://example.com/page"))

    assert html == "<html><body>Hello</body></html>"


def test_non_html_content_is_rejected():
    fetcher = make_fetcher(
        lambda r: httpx.Response(200, content=b"%PDF-1.7", headers={"content-type": "application/pdf"})
    )

    assert asyncio.run(fetcher.fetch("https://example.com/paper.pdf")) is None


def test_error_status_returns_none():
    fetcher = make_fetcher(lambda r: html_response("<p>missing</p>", status=404))

    assert asyncio.run(fetcher.fetch("https://example.com/gone")) is None


def test_non_http_scheme_is_skipped_without_a_request():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return html_response("<p>should not be fetched</p>")

    fetcher = make_fetcher(handler)

    assert asyncio.run(fetcher.fetch("file:///etc/passwd")) is None
    assert asyncio.run(fetcher.fetch("ftp://example.com/x")) is None
    assert calls == []


def test_network_error_returns_none():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    assert asyncio.run(make_fetcher(handler).fetch("https://example.com/down")) is None


def test_unexpected_error_returns_none():
    def handler(request: httpx.Request) -> httpx.Response:
        raise RuntimeError("something unexpected")

    assert asyncio.run(make_fetcher(handler).fetch("https://example.com/boom")) is None


def test_oversized_page_is_truncated_at_byte_cap():
    big_body = "<p>" + "x" * 5000 + "</p>"
    fetcher = make_fetcher(lambda r: html_response(big_body), max_bytes=100)

    html = asyncio.run(fetcher.fetch("https://example.com/big"))

    assert html is not None
    assert len(html.encode("utf-8")) == 100


def test_fetch_many_maps_each_url_to_its_result():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ok":
            return html_response("<p>ok</p>")
        return httpx.Response(500)

    results = asyncio.run(
        make_fetcher(handler).fetch_many(["https://e.example/ok", "https://e.example/bad"])
    )

    assert results == {"https://e.example/ok": "<p>ok</p>", "https://e.example/bad": None}
