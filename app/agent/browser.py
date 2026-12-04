"""Headless-browser fallback for pages that plain HTTP fetching cannot read.

Some pages are rendered by JavaScript, or block non-browser clients. For those,
the plain fetcher gets little or no text. This module loads the page in headless
Chromium (via Playwright) and returns the rendered HTML.

Playwright is optional. If it is not installed, or the browser is not set up,
the fetcher reports itself as unavailable and the runner keeps the snippets.
"""

import asyncio
import logging
from urllib.parse import urlparse

from app.agent.urlguard import UnsafeURLError, check_public_url

logger = logging.getLogger(__name__)

# Resource types that do not contribute readable text. Blocking them speeds up loads.
BLOCKED_RESOURCE_TYPES = {"image", "media", "font", "stylesheet"}


async def _guard_request(route, request) -> None:
    """Abort heavy resources and any request to a non-public address, including redirects."""
    if request.resource_type in BLOCKED_RESOURCE_TYPES:
        await route.abort()
        return
    try:
        await check_public_url(request.url)
    except UnsafeURLError as exc:
        logger.info("Browser blocked request: %s", exc)
        await route.abort()
        return
    await route.continue_()


class BrowserFetcher:
    def __init__(
        self,
        timeout_seconds: float = 15.0,
        max_concurrency: int = 2,
        max_bytes: int = 2_000_000,
        executable_path: str | None = None,
    ) -> None:
        self._timeout_ms = int(timeout_seconds * 1000)
        self._executable_path = executable_path or None
        self._max_bytes = max_bytes
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._playwright = None
        self._browser = None
        self._start_lock = asyncio.Lock()
        self._unavailable_reason: str | None = None

    @property
    def unavailable_reason(self) -> str | None:
        """Why the browser cannot be used, or None if it is available or not yet tried."""
        return self._unavailable_reason

    async def fetch_many(self, urls: list[str]) -> dict[str, str | None]:
        results = await asyncio.gather(*(self.fetch(url) for url in urls))
        return dict(zip(urls, results))

    async def fetch(self, url: str) -> str | None:
        if urlparse(url).scheme not in ("http", "https"):
            return None
        browser = await self._get_browser()
        if browser is None:
            return None

        async with self._semaphore:
            context = None
            try:
                context = await browser.new_context(
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
                    ),
                )
                page = await context.new_page()
                await page.route("**/*", _guard_request)
                await page.goto(url, wait_until="domcontentloaded", timeout=self._timeout_ms)
                html = await page.content()
                return html[: self._max_bytes]
            except Exception as exc:  # a broken page must not break the research job
                logger.info("Browser could not load %s: %s", url, exc)
                return None
            finally:
                if context is not None:
                    await context.close()

    async def close(self) -> None:
        """Shut down the browser. Safe to call more than once or before any fetch."""
        if self._browser is not None:
            await self._browser.close()
            self._browser = None
        if self._playwright is not None:
            await self._playwright.stop()
            self._playwright = None

    async def _get_browser(self):
        if self._browser is not None or self._unavailable_reason is not None:
            return self._browser

        async with self._start_lock:
            if self._browser is not None or self._unavailable_reason is not None:
                return self._browser
            try:
                from playwright.async_api import async_playwright
            except ImportError:
                self._unavailable_reason = "playwright is not installed"
                logger.warning("Browser fallback disabled: %s", self._unavailable_reason)
                return None

            try:
                self._playwright = await async_playwright().start()
                self._browser = await self._playwright.chromium.launch(
                    headless=True,
                    executable_path=self._executable_path,
                )
            except Exception as exc:  # usually means `playwright install chromium` was not run
                self._unavailable_reason = f"Chromium could not be launched: {exc}"
                logger.warning("Browser fallback disabled: %s", self._unavailable_reason)
                await self.close()
                return None
            return self._browser
