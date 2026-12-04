"""Web search providers used by the research agent."""

import asyncio
from typing import Protocol

import httpx

from app.agent.retry import send_with_retry
from app.schemas import MediaItem, Source

TAVILY_URL = "https://api.tavily.com/search"
GOOGLE_CSE_URL = "https://www.googleapis.com/customsearch/v1"
GOOGLE_CSE_MAX_NUM = 10  # Programmable Search returns at most 10 results per call
# SearXNG safe-search levels: 0 = none, 1 = moderate, 2 = strict.
# Sent on every request so the instance's own default cannot filter results.
SAFESEARCH_OFF = 0


class SearchError(RuntimeError):
    """Raised when a search provider call fails."""


class SearchProvider(Protocol):
    async def search(self, query: str, max_results: int) -> list[Source]: ...


class SearXNGSearch:
    """Self-hosted SearXNG metasearch instance, queried through its JSON API.

    The instance must allow the `json` output format (`search.formats` in its
    settings.yml includes `json`).
    """

    def __init__(self, base_url: str, client: httpx.AsyncClient | None = None) -> None:
        if not base_url:
            raise SearchError("SEARXNG_URL is not set")
        self._search_url = base_url.rstrip("/") + "/search"
        self._client = client or httpx.AsyncClient(timeout=20.0)

    async def search(self, query: str, max_results: int) -> list[Source]:
        try:
            response = await send_with_retry(
                lambda: self._client.get(
                    self._search_url,
                    params={"q": query, "format": "json", "safesearch": SAFESEARCH_OFF},
                    headers={"Accept": "application/json"},
                )
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SearchError(f"SearXNG search failed for {query!r}: {exc}") from exc

        try:
            results = response.json().get("results", [])
        except ValueError as exc:
            raise SearchError(
                "SearXNG did not return JSON; enable 'json' in search.formats"
            ) from exc

        return [
            Source(
                title=item.get("title") or item.get("url", ""),
                url=item.get("url", ""),
                snippet=(item.get("content") or "")[:1000],
            )
            for item in results[:max_results]
            if item.get("url")
        ]

    async def search_media(self, query: str, max_results: int) -> list[MediaItem]:
        """Image and video results for the query. These are returned to the caller, never to a model."""
        per_category = await asyncio.gather(
            self._media_category(query, "images", "image", max_results),
            self._media_category(query, "videos", "video", max_results),
        )
        items: list[MediaItem] = []
        seen: set[str] = set()
        for category_items in per_category:
            for item in category_items:
                if item.url not in seen:
                    seen.add(item.url)
                    items.append(item)
        return items

    async def _media_category(self, query: str, category: str, kind: str, max_results: int) -> list[MediaItem]:
        try:
            response = await send_with_retry(
                lambda: self._client.get(
                    self._search_url,
                    params={
                        "q": query,
                        "format": "json",
                        "categories": category,
                        "safesearch": SAFESEARCH_OFF,
                    },
                    headers={"Accept": "application/json"},
                )
            )
            response.raise_for_status()
            results = response.json().get("results", [])
        except (httpx.HTTPError, ValueError) as exc:
            raise SearchError(f"SearXNG {category} search failed for {query!r}: {exc}") from exc

        items: list[MediaItem] = []
        for item in results[:max_results]:
            url = item.get("url")
            if not url:
                continue
            thumbnail = item.get("thumbnail_src") or item.get("thumbnail") or item.get("img_src")
            items.append(
                MediaItem(
                    kind=kind,
                    title=item.get("title") or url,
                    url=url,
                    thumbnail_url=thumbnail or None,
                    engine=item.get("engine", ""),
                )
            )
        return items


class GoogleCSESearch:
    """Google Programmable Search (Custom Search Engine) JSON API."""

    def __init__(
        self,
        api_key: str,
        engine_id: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key or not engine_id:
            raise SearchError("GOOGLE_CSE_API_KEY and GOOGLE_CSE_ID must both be set")
        self._api_key = api_key
        self._engine_id = engine_id
        self._client = client or httpx.AsyncClient(timeout=20.0)

    async def search(self, query: str, max_results: int) -> list[Source]:
        try:
            response = await send_with_retry(
                lambda: self._client.get(
                    GOOGLE_CSE_URL,
                    params={
                        "key": self._api_key,
                        "cx": self._engine_id,
                        "q": query,
                        "num": min(max_results, GOOGLE_CSE_MAX_NUM),
                    },
                )
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SearchError(f"Google CSE search failed for {query!r}: {exc}") from exc

        items = response.json().get("items", [])
        return [
            Source(
                title=item.get("title") or item.get("link", ""),
                url=item.get("link", ""),
                snippet=(item.get("snippet") or "")[:1000],
            )
            for item in items
            if item.get("link")
        ]


class TavilySearch:
    def __init__(self, api_key: str, client: httpx.AsyncClient | None = None) -> None:
        if not api_key:
            raise SearchError("TAVILY_API_KEY is not set")
        self._api_key = api_key
        self._client = client or httpx.AsyncClient(timeout=20.0)

    async def search(self, query: str, max_results: int) -> list[Source]:
        try:
            response = await send_with_retry(
                lambda: self._client.post(
                    TAVILY_URL,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    json={
                        "query": query,
                        "max_results": max_results,
                        "search_depth": "basic",
                    },
                )
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SearchError(f"Tavily search failed for {query!r}: {exc}") from exc

        results = response.json().get("results", [])
        return [
            Source(
                title=item.get("title") or item.get("url", ""),
                url=item.get("url", ""),
                snippet=(item.get("content") or "")[:1000],
            )
            for item in results
            if item.get("url")
        ]
