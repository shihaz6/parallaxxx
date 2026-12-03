"""Shared test fixtures. Tests never call the real Anthropic or Tavily APIs."""

import pytest
from fastapi.testclient import TestClient

from app.agent.runner import ResearchRunner
from app.dependencies import get_job_store, get_research_runner
from app.main import app
from app.schemas import Source
from app.store import JobStore


class FakeSearch:
    def __init__(self, results: dict[str, list[Source]] | None = None, fail: bool = False) -> None:
        self.results = results or {}
        self.fail = fail
        self.calls: list[str] = []

    async def search(self, query: str, max_results: int) -> list[Source]:
        self.calls.append(query)
        if self.fail:
            raise RuntimeError("search provider down")
        return self.results.get(query, [])


class FakeLLM:
    def __init__(self, queries: list[str] | None = None, report: str = "Report [1].") -> None:
        self.queries = queries if queries is not None else ["query one", "query two"]
        self.report = report
        self.written_with: list[Source] = []

    async def plan_queries(self, question: str, max_queries: int) -> list[str]:
        return self.queries[:max_queries]

    async def write_report(self, question: str, sources: list[Source]) -> str:
        self.written_with = sources
        return self.report


@pytest.fixture
def store() -> JobStore:
    return JobStore()


@pytest.fixture
def fake_search() -> FakeSearch:
    return FakeSearch(
        results={
            "query one": [
                Source(title="A", url="https://a.example", snippet="alpha"),
                Source(title="B", url="https://b.example", snippet="beta"),
            ],
            "query two": [
                Source(title="B again", url="https://b.example", snippet="beta"),
                Source(title="C", url="https://c.example", snippet="gamma"),
            ],
        }
    )


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def client(store, fake_search, fake_llm):
    runner = ResearchRunner(
        store=store,
        search=fake_search,
        llm=fake_llm,
        max_search_queries=4,
        max_results_per_query=5,
    )
    app.dependency_overrides[get_job_store] = lambda: store
    app.dependency_overrides[get_research_runner] = lambda: runner
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
