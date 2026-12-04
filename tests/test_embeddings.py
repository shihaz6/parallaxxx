"""Tests for the Voyage embedding client and the passage selection that uses it."""

import asyncio
import json

import httpx
import pytest

from app.agent.embeddings import EmbeddingError, VoyageEmbedder
from app.agent.retrieval import chunk_text, select_relevant_passages, select_within_budget


def voyage_response(vectors: list[list[float]], reverse: bool = False) -> httpx.Response:
    items = [{"index": i, "embedding": v, "object": "embedding"} for i, v in enumerate(vectors)]
    if reverse:
        items.reverse()
    return httpx.Response(200, json={"object": "list", "data": items, "model": "voyage-3.5"})


def make_embedder(handler, batch_size: int = 128) -> VoyageEmbedder:
    return VoyageEmbedder(
        api_key="test-key",
        model="voyage-3.5",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        batch_size=batch_size,
    )


def test_request_goes_to_voyage_with_model_input_type_and_key():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return voyage_response([[0.1, 0.2]])

    vectors = asyncio.run(make_embedder(handler).embed(["a passage"], input_type="document"))

    assert vectors == [[0.1, 0.2]]
    assert seen["url"] == "https://api.voyageai.com/v1/embeddings"
    assert seen["auth"] == "Bearer test-key"
    assert seen["body"] == {"model": "voyage-3.5", "input": ["a passage"], "input_type": "document"}


def test_vectors_are_returned_in_input_order_even_if_the_service_reorders_them():
    handler = lambda r: voyage_response([[1.0], [2.0]], reverse=True)  # noqa: E731

    vectors = asyncio.run(make_embedder(handler).embed(["first", "second"], input_type="document"))

    assert vectors == [[1.0], [2.0]]


def test_large_inputs_are_sent_in_batches():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        size = len(json.loads(request.content)["input"])
        return voyage_response([[float(i)] for i in range(size)])

    vectors = asyncio.run(make_embedder(handler, batch_size=2).embed(["a", "b", "c", "d", "e"], "document"))

    assert len(vectors) == 5
    assert calls["n"] == 3


def test_http_failure_raises_embedding_error():
    embedder = make_embedder(lambda r: httpx.Response(401, json={"detail": "bad key"}))

    with pytest.raises(EmbeddingError):
        asyncio.run(embedder.embed(["x"], input_type="query"))


def test_response_with_missing_vectors_raises_embedding_error():
    embedder = make_embedder(lambda r: httpx.Response(200, json={"data": []}))

    with pytest.raises(EmbeddingError):
        asyncio.run(embedder.embed(["x"], input_type="query"))


def test_missing_key_is_rejected_when_building_the_client():
    with pytest.raises(EmbeddingError):
        VoyageEmbedder(api_key="", model="voyage-3.5")


def test_chunks_overlap_and_cover_the_whole_text():
    text = " ".join(f"word{i}" for i in range(2000))

    chunks = chunk_text(text, chunk_chars=300, overlap=50)

    assert len(chunks) > 5
    assert chunks[0].startswith("word0 ")
    assert chunks[-1].endswith("word1999")
    assert all(len(chunk) <= 300 for chunk in chunks)


def test_selection_keeps_the_most_similar_chunks_in_document_order():
    chunks = ["alpha intro", "the evidence shows X", "beta filler", "more evidence here"]
    vectors = [[0.0, 1.0], [1.0, 0.0], [0.0, 1.0], [0.9, 0.1]]

    selected = select_within_budget(chunks, vectors, query_vector=[1.0, 0.0], budget_chars=45)

    assert "the evidence shows X" in selected
    assert "more evidence here" in selected
    assert "alpha intro" not in selected
    assert selected.index("the evidence shows X") < selected.index("more evidence here")


def test_selection_never_exceeds_the_budget():
    chunks = ["x" * 500, "y" * 500, "z" * 500]
    vectors = [[1.0, 0.0], [0.9, 0.1], [0.8, 0.2]]

    selected = select_within_budget(chunks, vectors, query_vector=[1.0, 0.0], budget_chars=800)

    assert len(selected) <= 800


def test_selection_for_documents_uses_one_query_embedding():
    calls = []

    class Recording:
        async def embed(self, texts, input_type):
            calls.append((len(texts), input_type))
            return [[1.0, 0.0] if "evidence" in t else [0.0, 1.0] for t in texts]

    documents = {"https://a.example": "background " * 400 + " the evidence shows X " + "more text " * 400}

    result = asyncio.run(select_relevant_passages(Recording(), "what is the evidence?", documents, 1500))

    assert "the evidence shows X" in result["https://a.example"]
    assert calls[-1] == (1, "query")
    assert calls[0][1] == "document"
