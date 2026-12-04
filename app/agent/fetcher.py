"""Downloads the text of source pages for the research agent.

HTML pages are returned as HTML. PDF documents (government statements, court
filings, think-tank reports, academic papers) are converted to text and wrapped
in simple HTML, so the cleaner handles both the same way.

Failures never raise. A page that cannot be fetched, is neither HTML nor a
readable PDF, or is an error page comes back as `None`, and the runner falls
back to the search snippet for that source.
"""

import asyncio
import html
import io
import logging
from collections.abc import Callable
from urllib.parse import urlparse

import httpx
from pypdf import PdfReader

from app.agent.urlguard import UnsafeURLError, check_public_url, public_only_hook
from app.agent.youtube import OEMBED_URL, transcript_text, video_id_from_url

logger = logging.getLogger(__name__)

HTML_CONTENT_TYPES = ("text/html", "application/xhtml+xml")
PDF_CONTENT_TYPES = ("application/pdf", "application/x-pdf")
# Some servers send PDFs as a generic binary type, so the URL's extension is checked too.
GENERIC_BINARY_TYPES = ("application/octet-stream", "")
USER_AGENT = "research-agent/0.1 (+research bot; respects normal HTTP behaviour)"


class PageFetcher:
    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 10.0,
        max_bytes: int = 2_000_000,
        max_concurrency: int = 5,
        max_pdf_bytes: int = 20_000_000,
        max_pdf_pages: int = 30,
        transcript_fetcher: Callable[[str], str | None] | None = None,
    ) -> None:
        self._transcripts = transcript_fetcher or transcript_text
        self._client = client or httpx.AsyncClient(
            timeout=timeout_seconds,
            follow_redirects=True,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/pdf",
            },
            # Every request, including each redirect hop, must resolve to a public address.
            event_hooks={"request": [public_only_hook()]},
        )
        self._max_bytes = max_bytes
        self._max_pdf_bytes = max_pdf_bytes
        self._max_pdf_pages = max_pdf_pages
        self._semaphore = asyncio.Semaphore(max_concurrency)

    async def fetch_many(self, urls: list[str]) -> dict[str, str | None]:
        """Fetch several pages concurrently. Maps each URL to its HTML, or None."""
        results = await asyncio.gather(*(self.fetch(url) for url in urls))
        return dict(zip(urls, results))

    async def fetch(self, url: str) -> str | None:
        if not _is_http_url(url):
            logger.info("Skipping non-HTTP URL %s", url)
            return None

        video_id = video_id_from_url(url)
        if video_id is not None:
            return await self._youtube_document(url, video_id)

        async with self._semaphore:
            try:
                await check_public_url(url)
                async with self._client.stream("GET", url) as response:
                    if response.status_code >= 400:
                        logger.info("Page %s returned HTTP %d", url, response.status_code)
                        return None
                    media_type = _media_type(response.headers.get("content-type", ""))
                    if media_type in HTML_CONTENT_TYPES:
                        body = await _read_limited(response, self._max_bytes)
                        return body.decode(response.encoding or "utf-8", errors="replace")
                    if _is_pdf(media_type, url):
                        body = await _read_limited(response, self._max_pdf_bytes)
                        text = await asyncio.to_thread(pdf_to_text, body, self._max_pdf_pages)
                        return _as_html(text) if text else None
                    logger.info("Page %s is neither HTML nor PDF", url)
                    return None
            except UnsafeURLError as exc:
                logger.info("Refusing to fetch %s: %s", url, exc)
            except httpx.HTTPError as exc:
                logger.info("Could not fetch %s: %s", url, exc)
            except Exception:  # never let one bad page break the research job
                logger.exception("Unexpected error fetching %s", url)
        return None

    async def _youtube_document(self, url: str, video_id: str) -> str | None:
        """The video's captions, prefixed with the publishing channel so its framing can be told apart."""
        async with self._semaphore:
            text = await asyncio.to_thread(self._transcripts, video_id)
            if not text:
                return None
            channel = await self.youtube_channel(url)
        if channel:
            text = f"Channel: {channel}. {text}"
        return _as_html(text)

    async def youtube_channel(self, url: str) -> str | None:
        """The channel name from YouTube's public oEmbed data. One request. None if it cannot be read."""
        try:
            response = await self._client.get(OEMBED_URL, params={"url": url, "format": "json"})
            response.raise_for_status()
            name = response.json().get("author_name")
        except Exception as exc:  # the label is optional; the captions are still useful without it
            logger.info("No channel name for %s: %s", url, exc)
            return None
        return name.strip() if isinstance(name, str) and name.strip() else None


def pdf_to_text(data: bytes, max_pages: int) -> str | None:
    """Extract the text of the first `max_pages` pages. Returns None if nothing readable is found.

    Encrypted documents are opened with an empty password, which many public PDFs use.
    A page that cannot be read is skipped, and the rest of the document is kept.
    """
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            reader.decrypt("")
    except Exception as exc:  # corrupt, truncated or still-encrypted files
        logger.info("Could not open PDF: %s", exc)
        return None

    parts: list[str] = []
    for index, page in enumerate(reader.pages):
        if index >= max_pages:
            break
        try:
            parts.append(page.extract_text() or "")
        except Exception as exc:
            logger.info("Skipping unreadable PDF page %d: %s", index + 1, exc)

    lines = [line.strip() for line in "\n".join(parts).splitlines()]
    text = "\n".join(line for line in lines if line)
    return text or None


def _as_html(text: str) -> str:
    """Wrap plain text as HTML, so the shared cleaner can process it."""
    paragraphs = "".join(f"<p>{html.escape(line)}</p>" for line in text.splitlines())
    return f"<html><body><article>{paragraphs}</article></body></html>"


def _is_http_url(url: str) -> bool:
    return urlparse(url).scheme in ("http", "https")


def _media_type(content_type: str) -> str:
    return content_type.split(";", 1)[0].strip().lower()


def _is_pdf(media_type: str, url: str) -> bool:
    if media_type in PDF_CONTENT_TYPES:
        return True
    return media_type in GENERIC_BINARY_TYPES and urlparse(url).path.lower().endswith(".pdf")


async def _read_limited(response: httpx.Response, max_bytes: int) -> bytes:
    """Read up to `max_bytes`. Very large documents are kept as a partial body."""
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
