"""Tests for ranking search results by relevance before any page is fetched."""

import asyncio

from app.agent.cache import TTLCache
from app.agent.embeddings import EmbeddingError
from app.agent.runner import ResearchRunner
from app.schemas import JobStatus, Source
from tests.conftest import FakeLLM, FakeSearch

QUESTION = "What does the evidence show about the filing?"


class RecordingFetcher:
    def __init__(self) -> None:
        self.fetched: list[str] = []

    async def fetch_many(self, urls):
        self.fetched.extend(urls)
        return {url: "<html><body><article><p>Page text.</p></article></body></html>" for url in urls}


class KeywordEmbedder:
    async def embed(self, texts, input_type):
        return [[1.0, 0.0] if "evidence" in text.lower() else [0.0, 1.0] for text in texts]


class BrokenEmbedder:
    async def embed(self, texts, input_type):
        raise EmbeddingError("embedding service down")


def results_in_search_order() -> list[Source]:
    return [
        Source(title="Off topic 1", url="https://a.example", snippet="cats and dogs"),
        Source(title="Off topic 2", url="https://b.example", snippet="weather report"),
        Source(title="Off topic 3", url="https://c.example", snippet="sports scores"),
        Source(title="Relevant", url="https://d.example", snippet="the evidence about the filing"),
    ]


def run_job(store, embedder, max_sources: int):
    fetcher = RecordingFetcher()
    llm = FakeLLM(queries=["filing"])
    search = FakeSearch(results={"filing": results_in_search_order()})
    runner = ResearchRunner(
        store=store,
        search=search,
        llm=llm,
        max_search_queries=4,
        max_results_per_query=5,
        max_research_rounds=1,
        page_fetcher=fetcher,
        page_cache=TTLCache(ttl_seconds=0, max_entries=0),
        embedder=embedder,
        max_sources=max_sources,
    )
    job = store.create(QUESTION)
    result = asyncio.run(runner.run(job.id))
    return result, fetcher


def test_most_relevant_source_is_kept_and_fetched_even_when_searched_last(store):
    result, fetcher = run_job(store, KeywordEmbedder(), max_sources=1)

    assert result.status == JobStatus.COMPLETED
    assert fetcher.fetched == ["https://d.example"]
    assert [s.url for s in result.sources] == ["https://d.example"]


def test_only_the_most_relevant_sources_are_fetched_and_ordered_first(store):
    result, fetcher = run_job(store, KeywordEmbedder(), max_sources=2)

    assert fetcher.fetched[0] == "https://d.example"
    assert len(result.sources) == 2


def test_without_an_embedder_the_first_sources_in_search_order_are_kept(store):
    result, fetcher = run_job(store, embedder=None, max_sources=2)

    assert [s.url for s in result.sources] == ["https://a.example", "https://b.example"]
    assert fetcher.fetched == ["https://a.example", "https://b.example"]


def test_embedding_failure_falls_back_to_search_order(store):
    result, fetcher = run_job(store, BrokenEmbedder(), max_sources=2)

    assert result.status == JobStatus.COMPLETED
    assert fetcher.fetched == ["https://a.example", "https://b.example"]
