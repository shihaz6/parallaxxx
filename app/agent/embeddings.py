"""Text embeddings from Voyage AI, used to find the passages of a long document that match a question."""

import hashlib
from typing import Protocol

import httpx

from app.agent.cache import TTLCache
from app.agent.retry import send_with_retry

VOYAGE_EMBEDDINGS_URL = "https://api.voyageai.com/v1/embeddings"
# Voyage accepts at most 128 inputs per request.
VOYAGE_MAX_INPUTS = 128


class EmbeddingError(RuntimeError):
    """Raised when the embedding service fails or returns something unusable."""


class Embedder(Protocol):
    async def embed(self, texts: list[str], input_type: str) -> list[list[float]]: ...


class CachingEmbedder:
    """Reuses vectors for text it has already embedded, so repeated sources and questions cost no calls.

    Entries are keyed by input type and a hash of the text. Only texts missing from the
    cache are sent to the inner embedder, and each distinct missing text is sent once.
    """

    def __init__(self, inner: Embedder, cache: TTLCache[tuple[str, str], list[float]]) -> None:
        self._inner = inner
        self._cache = cache

    async def embed(self, texts: list[str], input_type: str) -> list[list[float]]:
        keys = [(input_type, hashlib.sha256(text.encode("utf-8")).hexdigest()) for text in texts]
        results: list[list[float] | None] = [self._cache.get(key) for key in keys]
        missing = [index for index, vector in enumerate(results) if vector is None]
        if missing:
            unique = list(dict.fromkeys(texts[index] for index in missing))
            fetched = dict(zip(unique, await self._inner.embed(unique, input_type)))
            for index in missing:
                vector = fetched[texts[index]]
                self._cache.set(keys[index], vector)
                results[index] = vector
        return [vector for vector in results if vector is not None]


class VoyageEmbedder:
    """Embeds text with Voyage AI. `input_type` is "document" for stored text and "query" for questions."""

    def __init__(
        self,
        api_key: str,
        model: str,
        client: httpx.AsyncClient | None = None,
        batch_size: int = VOYAGE_MAX_INPUTS,
    ) -> None:
        if not api_key:
            raise EmbeddingError("VOYAGE_API_KEY is not set")
        self._api_key = api_key
        self._model = model
        self._client = client or httpx.AsyncClient(timeout=60.0)
        self._batch_size = min(batch_size, VOYAGE_MAX_INPUTS)

    async def embed(self, texts: list[str], input_type: str) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            vectors.extend(await self._embed_batch(texts[start : start + self._batch_size], input_type))
        return vectors

    async def _embed_batch(self, batch: list[str], input_type: str) -> list[list[float]]:
        body = {"model": self._model, "input": batch, "input_type": input_type}
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        try:
            response = await send_with_retry(
                lambda: self._client.post(VOYAGE_EMBEDDINGS_URL, headers=headers, json=body)
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise EmbeddingError(f"Voyage embedding request failed: {exc}") from exc

        try:
            items = sorted(response.json()["data"], key=lambda item: item["index"])
            vectors = [item["embedding"] for item in items]
        except (ValueError, KeyError, TypeError) as exc:
            raise EmbeddingError("Voyage response had no embeddings") from exc
        if len(vectors) != len(batch):
            raise EmbeddingError(f"Voyage returned {len(vectors)} embeddings for {len(batch)} inputs")
        return vectors
