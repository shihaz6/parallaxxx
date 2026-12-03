"""Tests for the headless browser fetcher.

Most tests do not need a browser. The last one loads a real page and is
skipped if Chromium is not installed or the network is unavailable.
"""

import asyncio
import sys

import pytest

from app.agent.browser import BrowserFetcher
from app.config import get_settings


def test_non_http_url_is_skipped_without_starting_a_browser():
    fetcher = BrowserFetcher()

    assert asyncio.run(fetcher.fetch("file:///etc/passwd")) is None
    assert fetcher.unavailable_reason is None
    assert asyncio.run(fetcher.close()) is None


def test_missing_playwright_disables_fallback_cleanly(monkeypatch):
    # Setting the module to None makes `from playwright.async_api import ...` raise ImportError.
    monkeypatch.setitem(sys.modules, "playwright.async_api", None)
    fetcher = BrowserFetcher()

    result = asyncio.run(fetcher.fetch("https://example.com"))

    assert result is None
    assert fetcher.unavailable_reason == "playwright is not installed"


def test_close_is_safe_before_any_fetch():
    fetcher = BrowserFetcher()

    asyncio.run(fetcher.close())
    asyncio.run(fetcher.close())  # second call is a no-op

    assert fetcher.unavailable_reason is None


def test_fetch_many_returns_a_result_per_url(monkeypatch):
    monkeypatch.setitem(sys.modules, "playwright.async_api", None)
    fetcher = BrowserFetcher()

    results = asyncio.run(fetcher.fetch_many(["https://a.example", "file:///x"]))

    assert results == {"https://a.example": None, "file:///x": None}


def test_loads_a_real_page_when_chromium_is_available():
    settings = get_settings()
    fetcher = BrowserFetcher(
        timeout_seconds=30,
        executable_path=settings.browser_executable_path or None,
    )

    try:
        html = asyncio.run(fetcher.fetch("https://example.com"))
    finally:
        asyncio.run(fetcher.close())

    if fetcher.unavailable_reason is not None:
        pytest.skip(f"Chromium not available: {fetcher.unavailable_reason}")
    if html is None:
        pytest.skip("could not reach example.com (network unavailable)")
    assert "Example Domain" in html
