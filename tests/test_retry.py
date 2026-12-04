"""Tests for retrying transient failures, and for a failed coverage check not sinking a job."""

import asyncio

import httpx
import pytest

from app.agent import retry
from app.agent.chat import ChatBackend, ChatError
from app.agent.llm import LLMError
from app.agent.retry import send_with_retry
from app.agent.runner import ResearchRunner
from app.agent.search import SearchError, SearXNGSearch
from app.schemas import JobStatus, Source
from tests.conftest import FakeLLM, FakeSearch


@pytest.fixture(autouse=True)
def no_backoff_wait(monkeypatch):
    """Run retries without real waiting, and record any waits for inspection."""
    waits: list[float] = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(retry.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(retry, "DEFAULT_BASE_DELAY", 0.0)
    return waits


def scripted(*responses):
    """A send() that returns or raises each scripted item in turn, and counts calls."""
    calls = {"n": 0}
    items = list(responses)

    async def send():
        calls["n"] += 1
        item = items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return send, calls


def status(code: int, headers: dict | None = None) -> httpx.Response:
    return httpx.Response(code, headers=headers or {}, request=httpx.Request("GET", "https://x.example"))


def run(coro):
    return asyncio.run(coro)


def test_rate_limit_then_success_is_retried():
    send, calls = scripted(status(429), status(200))

    response = run(send_with_retry(send))

    assert response.status_code == 200
    assert calls["n"] == 2


def test_client_error_is_not_retried():
    send, calls = scripted(status(400), status(200))

    response = run(send_with_retry(send))

    assert response.status_code == 400
    assert calls["n"] == 1


def test_gives_up_after_the_last_attempt_and_returns_the_error_status():
    send, calls = scripted(status(503), status(503), status(503))

    response = run(send_with_retry(send, attempts=3))

    assert response.status_code == 503
    assert calls["n"] == 3


def test_dropped_connection_is_retried_then_succeeds():
    send, calls = scripted(httpx.ConnectError("refused"), status(200))

    response = run(send_with_retry(send))

    assert response.status_code == 200
    assert calls["n"] == 2


def test_last_transport_error_is_reraised():
    send, _ = scripted(httpx.ConnectError("a"), httpx.ConnectError("b"), httpx.ConnectError("c"))

    with pytest.raises(httpx.ConnectError):
        run(send_with_retry(send, attempts=3))


def test_retry_after_header_sets_the_wait(no_backoff_wait):
    send, _ = scripted(status(429, {"retry-after": "7"}), status(200))

    run(send_with_retry(send))

    assert no_backoff_wait == [7.0]


def test_backoff_doubles_between_attempts(monkeypatch, no_backoff_wait):
    monkeypatch.setattr(retry, "DEFAULT_BASE_DELAY", 1.0)
    send, _ = scripted(status(500), status(500), status(200))

    run(send_with_retry(send))

    assert no_backoff_wait == [1.0, 2.0]


def test_chat_backend_retries_a_rate_limited_model_call():
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(429, json={"error": "slow down"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "answer"}}]})

    backend = ChatBackend(
        provider="groq",
        model="m",
        api_key="k",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    assert run(backend.complete("sys", "hi", 100)) == "answer"
    assert attempts["n"] == 2


def test_chat_backend_reports_an_error_after_retries_run_out():
    backend = ChatBackend(
        provider="groq",
        model="m",
        api_key="k",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(503))),
    )

    with pytest.raises(ChatError, match="request failed"):
        run(backend.complete("sys", "hi", 100))


def test_searxng_retries_a_transient_failure():
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(502)
        return httpx.Response(200, json={"results": [{"url": "https://a.example", "title": "A"}]})

    provider = SearXNGSearch(
        base_url="http://searx.test",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    sources = run(provider.search("q", max_results=5))

    assert [s.url for s in sources] == ["https://a.example"]
    assert attempts["n"] == 2


def test_searxng_still_reports_failure_when_retries_run_out():
    provider = SearXNGSearch(
        base_url="http://searx.test",
        client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(503))),
    )

    with pytest.raises(SearchError):
        run(provider.search("q", max_results=5))


class CoverageDownLLM(FakeLLM):
    async def assess_coverage(self, question, sources, queries_run, max_follow_ups):
        raise LLMError("planner rate limited")


def test_failed_coverage_check_still_completes_the_job(store):
    search = FakeSearch(results={"query one": [Source(title="A", url="https://a.example", snippet="s")]})
    runner = ResearchRunner(
        store=store,
        search=search,
        llm=CoverageDownLLM(queries=["query one"]),
        max_search_queries=4,
        max_results_per_query=5,
        max_research_rounds=3,
    )
    job = store.create("Survives a failed coverage check?")

    result = run(runner.run(job.id))

    assert result.status == JobStatus.COMPLETED
    assert result.report == "Report [1]."
    assert result.rounds == 1
