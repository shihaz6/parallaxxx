"""Tests for the OpenRouter LLM path, using an httpx mock transport (no network)."""

import asyncio
import json

import httpx
import pytest

from app.agent.llm import OPENROUTER_URL, LLMError, ResearchLLM
from app.schemas import Source


def make_llm(handler, api_key: str = "test-key") -> ResearchLLM:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return ResearchLLM(
        api_key=api_key,
        model="deepseek/deepseek-v4.1-flash",
        provider="openrouter",
        http_client=http,
    )


def chat_response(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": content}}]})


def test_sends_chat_request_to_openrouter_with_model_and_key():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return chat_response('["first query", "second query"]')

    queries = asyncio.run(make_llm(handler).plan_queries("What is RAG?", max_queries=4))

    assert seen["url"] == OPENROUTER_URL
    assert seen["auth"] == "Bearer test-key"
    assert seen["body"]["model"] == "deepseek/deepseek-v4.1-flash"
    assert seen["body"]["reasoning"] == {"enabled": False}
    assert seen["body"]["messages"][0]["role"] == "system"
    assert seen["body"]["messages"][1]["role"] == "user"
    assert "What is RAG?" in seen["body"]["messages"][1]["content"]
    assert queries == ["first query", "second query"]


def test_report_text_is_returned_from_message_content():
    llm = make_llm(lambda r: chat_response("# Report\nSources [1]."))

    report = asyncio.run(
        llm.write_report("Q?", [Source(title="A", url="https://a.example", snippet="alpha")])
    )

    assert report == "# Report\nSources [1]."


def test_http_error_raises_llm_error():
    llm = make_llm(lambda r: httpx.Response(401, json={"error": "invalid key"}))

    with pytest.raises(LLMError, match="OpenRouter request failed"):
        asyncio.run(llm.plan_queries("Q?", max_queries=2))


def test_response_without_choices_raises_llm_error():
    llm = make_llm(lambda r: httpx.Response(200, json={"unexpected": True}))

    with pytest.raises(LLMError, match="no message content"):
        asyncio.run(llm.plan_queries("Q?", max_queries=2))


def test_missing_openrouter_key_is_rejected():
    with pytest.raises(LLMError, match="OPENROUTER_API_KEY is not set"):
        ResearchLLM(api_key="", model="m", provider="openrouter")


def test_unknown_provider_is_rejected():
    with pytest.raises(LLMError, match="Unknown LLM provider"):
        ResearchLLM(api_key="k", model="m", provider="mystery")
