"""Picks the passages of a long document that are most relevant to a question.

A document is split into overlapping chunks. Each chunk and the question are
embedded, and the chunks closest to the question are kept, up to a character
budget. The kept chunks stay in their original order in the document.
"""

import math

from app.agent.cleaner import truncate
from app.agent.embeddings import Embedder

CHUNK_CHARS = 1200
CHUNK_OVERLAP = 150
MAX_CHUNKS_PER_DOCUMENT = 150
SEPARATOR = "\n…\n"


def chunk_text(text: str, chunk_chars: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Split text into chunks of about `chunk_chars`, each overlapping the previous one."""
    if chunk_chars <= overlap:
        raise ValueError("chunk_chars must be larger than overlap")
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + chunk_chars, len(text))
        if end < len(text):
            # Prefer to end a chunk at a whitespace boundary, so words are not cut in half.
            boundary = text.rfind(" ", start + chunk_chars // 2, end)
            if boundary > start:
                end = boundary
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return chunks


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def select_within_budget(
    chunks: list[str],
    vectors: list[list[float]],
    query_vector: list[float],
    budget_chars: int,
) -> str:
    """Keep the chunks most similar to the question that fit in `budget_chars`, in document order."""
    ranked = sorted(range(len(chunks)), key=lambda i: cosine(vectors[i], query_vector), reverse=True)
    chosen: list[int] = []
    used = 0
    for index in ranked:
        cost = len(chunks[index]) + len(SEPARATOR)
        if used + cost <= budget_chars:
            chosen.append(index)
            used += cost
    if not chosen:
        # Even the best chunk is larger than the budget: keep the start of it.
        return truncate(chunks[ranked[0]], budget_chars) if ranked else ""
    return SEPARATOR.join(chunks[index] for index in sorted(chosen))


async def select_relevant_passages(
    embedder: Embedder,
    question: str,
    documents: dict[str, str],
    budget_chars: int,
) -> dict[str, str]:
    """Return, for each document URL, a shortened text of at most `budget_chars` characters.

    All chunks and the question are embedded in as few requests as possible.
    Raises EmbeddingError if the embedding service fails.
    """
    chunks_by_url: dict[str, list[str]] = {}
    texts: list[str] = []
    spans: dict[str, tuple[int, int]] = {}
    for url, text in documents.items():
        chunks = chunk_text(text)[:MAX_CHUNKS_PER_DOCUMENT]
        chunks_by_url[url] = chunks
        spans[url] = (len(texts), len(texts) + len(chunks))
        texts.extend(chunks)

    vectors = await embedder.embed(texts, input_type="document") if texts else []
    query_vector = (await embedder.embed([question], input_type="query"))[0]

    result: dict[str, str] = {}
    for url, chunks in chunks_by_url.items():
        start, end = spans[url]
        result[url] = select_within_budget(chunks, vectors[start:end], query_vector, budget_chars)
    return result
