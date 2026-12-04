"""End-to-end checks that long documents reach the writer as their most relevant passages."""

import asyncio

from app.agent.cache import TTLCache
from app.agent.embeddings import EmbeddingError
from app.agent.runner import ResearchRunner
from app.schemas import JobStatus, Source
from tests.conftest import FakeLLM, FakeSearch

EVIDENCE = "The evidence shows the agency missed its filing deadline in March."
LONG_URL = "https://courts.example/long-filing.pdf"


def long_document() -> str:
    """Forty paragraphs; the relevant one sits well past the opening 6,000 characters."""
    paragraphs = [f"Paragraph {i}: " + "routine procedural background text. " * 8 for i in range(40)]
    paragraphs[35] = EVIDENCE
    return "\n".join(paragraphs)


class DocumentFetcher:
    async def fetch_many(self, urls):
        body = "".join(f"<p>{line}</p>" for line in long_document().split("\n"))
        return {url: f"<html><body><article>{body}</article></body></html>" for url in urls}


class KeywordEmbedder:
    """Puts text that mentions the evidence near the question, and everything else far away."""

    async def embed(self, texts, input_type):
        return [[1.0, 0.0] if "evidence" in text.lower() else [0.0, 1.0] for text in texts]


class BrokenEmbedder:
    async def embed(self, texts, input_type):
        raise EmbeddingError("embedding service down")


def run_job(store, embedder, question: str = "What does the evidence show about the filing?"):
    llm = FakeLLM(queries=["filing query"])
    search = FakeSearch(results={"filing query": [Source(title="Filing", url=LONG_URL, snippet="s")]})
    runner = ResearchRunner(
        store=store,
        search=search,
        llm=llm,
        max_search_queries=4,
        max_results_per_query=5,
        max_research_rounds=1,
        page_fetcher=DocumentFetcher(),
        max_page_chars=6000,
        page_cache=TTLCache(ttl_seconds=0, max_entries=0),
        embedder=embedder,
    )
    job = store.create(question)
    result = asyncio.run(runner.run(job.id))
    return result, llm


def writer_text(llm) -> str:
    return "\n".join(source.text for source in llm.written_with)


def test_writer_gets_the_relevant_passage_from_a_long_document(store):
    result, llm = run_job(store, KeywordEmbedder())

    assert result.status == JobStatus.COMPLETED
    assert EVIDENCE in writer_text(llm)
    assert all(len(source.text) <= 6000 for source in llm.written_with)


def test_without_an_embedder_a_long_document_keeps_its_opening(store):
    result, llm = run_job(store, embedder=None)

    assert result.status == JobStatus.COMPLETED
    assert "Paragraph 0:" in writer_text(llm)
    assert EVIDENCE not in writer_text(llm)
    assert all(len(source.text) <= 6000 for source in llm.written_with)


def test_embedding_failure_does_not_fail_the_job(store):
    result, llm = run_job(store, BrokenEmbedder())

    assert result.status == JobStatus.COMPLETED
    assert "Paragraph 0:" in writer_text(llm)


def test_short_documents_are_not_embedded(store):
    calls = []

    class Recording:
        async def embed(self, texts, input_type):
            calls.append(texts)
            return [[1.0, 0.0] for _ in texts]

    class ShortFetcher:
        async def fetch_many(self, urls):
            return {url: "<html><body><article><p>A short page about the filing.</p></article></body></html>" for url in urls}

    llm = FakeLLM(queries=["filing query"])
    search = FakeSearch(results={"filing query": [Source(title="Short", url="https://short.example", snippet="s")]})
    runner = ResearchRunner(
        store=store,
        search=search,
        llm=llm,
        max_search_queries=4,
        max_results_per_query=5,
        max_research_rounds=1,
        page_fetcher=ShortFetcher(),
        page_cache=TTLCache(ttl_seconds=0, max_entries=0),
        embedder=Recording(),
    )
    job = store.create("short documents only")
    asyncio.run(runner.run(job.id))

    # Ranking embeds titles and snippets only; a short page's text is never split and embedded.
    embedded = [text for batch in calls for text in batch]
    assert not any("A short page about the filing." in text for text in embedded)
    assert "A short page about the filing." in writer_text(llm)
