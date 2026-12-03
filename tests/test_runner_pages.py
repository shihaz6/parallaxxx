"""Tests that the research loop reads source pages and falls back to snippets."""

import asyncio

from app.agent.llm import CoverageAssessment
from app.agent.runner import ResearchRunner
from app.schemas import JobStatus, Source
from tests.conftest import FakeLLM, FakeSearch


class FakeFetcher:
    def __init__(self, pages: dict[str, str | None]) -> None:
        self.pages = pages
        self.requested: list[str] = []

    async def fetch_many(self, urls: list[str]) -> dict[str, str | None]:
        self.requested.extend(urls)
        return {url: self.pages.get(url) for url in urls}


def run_job(store, search, llm, fetcher):
    runner = ResearchRunner(
        store=store,
        search=search,
        llm=llm,
        max_search_queries=4,
        max_results_per_query=5,
        max_research_rounds=3,
        page_fetcher=fetcher,
        max_page_chars=500,
    )
    job = store.create("How do page fetchers work?")
    return asyncio.run(runner.run(job.id))


def test_cleaned_page_text_replaces_snippet_for_report(store, fake_search):
    fetcher = FakeFetcher(
        {
            "https://a.example": "<body><article>Full article text about alpha.</article></body>",
        }
    )
    llm = FakeLLM()

    job = run_job(store, fake_search, llm, fetcher)

    assert job.status == JobStatus.COMPLETED
    by_url = {s.url: s for s in llm.written_with}
    assert by_url["https://a.example"].text == "Full article text about alpha."
    # Page failed to fetch, so the snippet is used.
    assert by_url["https://b.example"].text == "beta"


def test_failed_fetch_keeps_snippet_and_job_still_completes(store, fake_search):
    fetcher = FakeFetcher({})  # every page fails
    llm = FakeLLM()

    job = run_job(store, fake_search, llm, fetcher)

    assert job.status == JobStatus.COMPLETED
    assert [s.text for s in llm.written_with] == ["alpha", "beta", "gamma"]


def test_each_page_is_fetched_only_once_across_rounds(store, fake_search):
    fake_search.results["query three"] = [
        Source(title="A again", url="https://a.example", snippet="alpha"),
        Source(title="D", url="https://d.example", snippet="delta"),
    ]
    fetcher = FakeFetcher({})
    llm = FakeLLM(
        assessments=[CoverageAssessment(sufficient=False, follow_up_queries=["query three"])]
    )

    run_job(store, fake_search, llm, fetcher)

    assert sorted(fetcher.requested) == [
        "https://a.example",
        "https://b.example",
        "https://c.example",
        "https://d.example",
    ]


def test_page_text_is_not_exposed_in_job_sources(store, fake_search):
    fetcher = FakeFetcher({"https://a.example": "<article>Secret page body.</article>"})

    job = run_job(store, fake_search, FakeLLM(), fetcher)

    dumped = job.model_dump()
    assert all("content" not in source for source in dumped["sources"])
    assert "Secret page body." not in str(dumped)
