"""Downloads the HTML of source pages for the research agent.

Failures never raise. A page that cannot be fetched, is not HTML, or is an
error page comes back as `None`, and the runner falls back to the search
snippet for that source.
"""

import asyncio
import logging
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

HTML_CONTENT_TYPES = ("text/html", "application/xhtml+xml")
USER_AGENT = "research-agent/0.1 (+research bot; respects normal HTTP behaviour)"


class PageFetcher:
    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 10.0,
        max_bytes: int = 2_000_000,
        max_concurrency: int = 5,
    ) -> None:
        self._client = client or httpx.AsyncClient(
            timeout=timeout_seconds,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
        )
        self._max_bytes = max_bytes
        self._semaphore = asyncio.Semaphore(max_concurrency)

    async def fetch_many(self, urls: list[str]) -> dict[str, str | None]:
        """Fetch several pages concurrently. Maps each URL to its HTML, or None."""
        results = await asyncio.gather(*(self.fetch(url) for url in urls))
        return dict(zip(urls, results))

    async def fetch(self, url: str) -> str | None:
        if not _is_http_url(url):
            logger.info("Skipping non-HTTP URL %s", url)
            return None

        async with self._semaphore:
            try:
                async with self._client.stream("GET", url) as response:
                    if response.status_code >= 400:
                        logger.info("Page %s returned HTTP %d", url, response.status_code)
                        return None
                    if not _is_html(response.headers.get("content-type", "")):
                        logger.info("Page %s is not HTML", url)
                        return None
                    body = await _read_limited(response, self._max_bytes)
                    return body.decode(response.encoding or "utf-8", errors="replace")
            except httpx.HTTPError as exc:
                logger.info("Could not fetch %s: %s", url, exc)
            except Exception:  # never let one bad page break the research job
                logger.exception("Unexpected error fetching %s", url)
        return None


def _is_http_url(url: str) -> bool:
    return urlparse(url).scheme in ("http", "https")


def _is_html(content_type: str) -> bool:
    media_type = content_type.split(";", 1)[0].strip().lower()
    return media_type in HTML_CONTENT_TYPES


async def _read_limited(response: httpx.Response, max_bytes: int) -> bytes:
    """Read up to `max_bytes`. Very large pages are kept as a partial body."""
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        remaining = max_bytes - total
        if len(chunk) >= remaining:
            chunks.append(chunk[:remaining])
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks)
