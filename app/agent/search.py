"""Web search providers used by the research agent."""

from typing import Protocol

import httpx

from app.schemas import Source

TAVILY_URL = "https://api.tavily.com/search"
GOOGLE_CSE_URL = "https://www.googleapis.com/customsearch/v1"
GOOGLE_CSE_MAX_NUM = 10  # Programmable Search returns at most 10 results per call


class SearchError(RuntimeError):
    """Raised when a search provider call fails."""


class SearchProvider(Protocol):
    async def search(self, query: str, max_results: int) -> list[Source]: ...


class TavilySearch:
    def __init__(self, api_key: str, client: httpx.AsyncClient | None = None) -> None:
        if not api_key:
            raise SearchError("TAVILY_API_KEY is not set")
        self._api_key = api_key
        self._client = client or httpx.AsyncClient(timeout=20.0)

    async def search(self, query: str, max_results: int) -> list[Source]:
        try:
            response = await self._client.post(
                TAVILY_URL,
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={
                    "query": query,
                    "max_results": max_results,
                    "search_depth": "basic",
                },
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
