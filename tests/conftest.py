"""Shared test fixtures. Tests never call real search or LLM APIs."""

import pytest


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    """Tests never touch real DNS: every hostname resolves to a public address.

    Tests that need specific addresses pass their own resolver to the URL check.
    """
    from app.agent import urlguard

    async def resolve(host):
        return ["93.184.216.34"]

    monkeypatch.setattr(urlguard, "resolve_host", resolve)
from fastapi.testclient import TestClient

from app.agent.llm import CoverageAssessment
from app.agent.runner import ResearchRunner
from app.dependencies import get_job_store, get_rate_limiter, get_research_runner
from app.ratelimit import SlidingWindowLimiter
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
    """Scripted LLM. `assessments` are returned in order by assess_coverage.

    When the script runs out, the coverage check reports sufficient coverage.
    """

    def __init__(
        self,
        queries: list[str] | None = None,
        report: str = "Report [1].",
        assessments: list[CoverageAssessment] | None = None,
        verifications: list | None = None,
        claims: list | None = None,
    ) -> None:
        self.queries = queries if queries is not None else ["query one", "query two"]
        self.report = report
        self.assessments = list(assessments or [])
        self.verifications = list(verifications or [])
        self.claims = list(claims or [])
        self.claim_calls = 0
        self.verify_calls = 0
        self.revision_calls: list[list[str]] = []
        self.assess_calls: list[list[str]] = []
        self.written_with: list[Source] = []

    async def plan_queries(self, question: str, max_queries: int) -> list[str]:
        return self.queries[:max_queries]

    async def assess_coverage(
        self,
        question: str,
        sources: list[Source],
        queries_run: list[str],
        max_follow_ups: int,
    ) -> CoverageAssessment:
        self.assess_calls.append(list(queries_run))
        if self.assessments:
            return self.assessments.pop(0)
        return CoverageAssessment(sufficient=True)

    async def write_report(
        self, question: str, sources: list[Source], revision_notes: list[str] | None = None
    ) -> str:
        self.written_with = sources
        self.revision_calls.append(list(revision_notes or []))
        return self.report

    async def verify_report(self, question: str, sources: list[Source], report: str):
        from app.agent.llm import VerificationResult

        self.verify_calls += 1
        if self.verifications:
            return self.verifications.pop(0)
        return VerificationResult(agrees=True)

    async def extract_claims(self, question: str, sources: list[Source], report: str):
        self.claim_calls += 1
        return list(self.claims)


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
        max_research_rounds=3,
    )
    app.dependency_overrides[get_job_store] = lambda: store
    app.dependency_overrides[get_research_runner] = lambda: runner
    # A fresh, unlimited limiter per test, so request counts never leak between tests.
    app.dependency_overrides[get_rate_limiter] = lambda: SlidingWindowLimiter(0, 60)
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
