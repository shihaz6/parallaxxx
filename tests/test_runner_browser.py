"""Tests that thin pages are retried in the browser, and that the better text wins."""

import asyncio

from app.agent.runner import ResearchRunner
from app.schemas import JobStatus, Source
from tests.conftest import FakeLLM, FakeSearch

LONG_ARTICLE = "<article>" + "Rendered by the browser. " * 40 + "</article>"
THIN_HTML = "<body><div id='root'></div></body>"  # what a JS-only shell looks like over plain HTTP


class FakeFetcher:
    def __init__(self, pages: dict[str, str | None]) -> None:
        self.pages = pages

    async def fetch_many(self, urls: list[str]) -> dict[str, str | None]:
        return {url: self.pages.get(url) for url in urls}


class FakeBrowser:
    def __init__(self, pages: dict[str, str | None]) -> None:
        self.pages = pages
        self.requested: list[str] = []

    async def fetch_many(self, urls: list[str]) -> dict[str, str | None]:
        self.requested.extend(urls)
        return {url: self.pages.get(url) for url in urls}


def run_job(store, search, llm, fetcher, browser, min_chars: int = 200):
    runner = ResearchRunner(
        store=store,
        search=search,
        llm=llm,
        max_search_queries=4,
        max_results_per_query=5,
        max_research_rounds=1,
        page_fetcher=fetcher,
        max_page_chars=5000,
        browser_fetcher=browser,
        browser_min_chars=min_chars,
    )
    job = store.create("Does the browser fallback help?")
    return asyncio.run(runner.run(job.id))


def test_thin_plain_page_is_retried_in_browser(store):
    search = FakeSearch(results={"query one": [Source(title="A", url="https://a.example", snippet="s")]})
    fetcher = FakeFetcher({"https://a.example": THIN_HTML})
    browser = FakeBrowser({"https://a.example": LONG_ARTICLE})
    llm = FakeLLM(queries=["query one"])

    job = run_job(store, search, llm, fetcher, browser)

    assert job.status == JobStatus.COMPLETED
    assert browser.requested == ["https://a.example"]
    assert "Rendered by the browser." in llm.written_with[0].text


def test_plain_page_with_enough_text_skips_the_browser(store):
    search = FakeSearch(results={"query one": [Source(title="A", url="https://a.example")]})
    fetcher = FakeFetcher({"https://a.example": LONG_ARTICLE})
    browser = FakeBrowser({})
    llm = FakeLLM(queries=["query one"])

    run_job(store, search, llm, fetcher, browser)

    assert browser.requested == []


def test_browser_text_is_used_only_if_it_is_longer(store):
    search = FakeSearch(results={"query one": [Source(title="A", url="https://a.example", snippet="s")]})
    # Plain page gives a little text; the browser gives less. The plain text should be kept.
    plain = "<article>Short but real plain text here.</article>"
    fetcher = FakeFetcher({"https://a.example": plain})
    browser = FakeBrowser({"https://a.example": "<article>Tiny.</article>"})
    llm = FakeLLM(queries=["query one"])

    run_job(store, search, llm, fetcher, browser, min_chars=500)

    assert llm.written_with[0].text == "Short but real plain text here."


def test_failed_plain_fetch_is_retried_in_browser(store):
    search = FakeSearch(results={"query one": [Source(title="A", url="https://a.example", snippet="s")]})
    fetcher = FakeFetcher({})  # plain HTTP is blocked (for example a 403)
    browser = FakeBrowser({"https://a.example": LONG_ARTICLE})
    llm = FakeLLM(queries=["query one"])

    run_job(store, search, llm, fetcher, browser)

    assert "Rendered by the browser." in llm.written_with[0].text


def test_browser_failure_falls_back_to_snippet(store):
    search = FakeSearch(results={"query one": [Source(title="A", url="https://a.example", snippet="the snippet")]})
    fetcher = FakeFetcher({"https://a.example": THIN_HTML})
    browser = FakeBrowser({})  # browser could not load the page
    llm = FakeLLM(queries=["query one"])

    job = run_job(store, search, llm, fetcher, browser)

    assert job.status == JobStatus.COMPLETED
    assert llm.written_with[0].text == "the snippet"


def test_no_browser_configured_behaves_as_before(store):
    search = FakeSearch(results={"query one": [Source(title="A", url="https://a.example", snippet="s")]})
    fetcher = FakeFetcher({"https://a.example": THIN_HTML})
    llm = FakeLLM(queries=["query one"])

    job = run_job(store, search, llm, fetcher, browser=None)

    assert job.status == JobStatus.COMPLETED
    assert llm.written_with[0].text == "s"
