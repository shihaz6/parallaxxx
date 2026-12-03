"""Tests for the chat backends and the planner/writer split. Uses mock transports, no network."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from app.agent.chat import ChatBackend, ChatError
from app.agent.llm import CoverageAssessment, LLMError, ResearchLLM
from app.schemas import Source


def make_backend(provider: str, handler, model: str = "some/model", api_key: str = "test-key") -> ChatBackend:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return ChatBackend(provider=provider, model=model, api_key=api_key, http_client=http)


def chat_response(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": content}}]})


def run(coro):
    return asyncio.run(coro)


# --- OpenRouter -------------------------------------------------------------

def test_openrouter_request_shape_and_reasoning_off():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return chat_response("answer")

    text = run(make_backend("openrouter", handler, model="deepseek/deepseek-v4.1-flash").complete("sys", "hi", 300))

    assert text == "answer"
    assert seen["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert seen["auth"] == "Bearer test-key"
    assert seen["body"]["model"] == "deepseek/deepseek-v4.1-flash"
    assert seen["body"]["reasoning"] == {"enabled": False}
    assert seen["body"]["messages"][0] == {"role": "system", "content": "sys"}


# --- Groq -------------------------------------------------------------------

def test_groq_request_shape_and_low_reasoning_effort():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return chat_response('["q1"]')

    text = run(make_backend("groq", handler, model="openai/gpt-oss-120b").complete("sys", "hi", 500))

    assert text == '["q1"]'
    assert seen["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert seen["auth"] == "Bearer test-key"
    assert seen["body"]["model"] == "openai/gpt-oss-120b"
    assert seen["body"]["reasoning_effort"] == "low"
    assert "reasoning" not in seen["body"]


# --- Errors -----------------------------------------------------------------

def test_http_error_raises_chat_error():
    backend = make_backend("groq", lambda r: httpx.Response(429, json={"error": "rate limited"}))

    with pytest.raises(ChatError, match="groq request failed"):
        run(backend.complete("s", "u", 10))


def test_response_without_choices_raises_chat_error():
    backend = make_backend("openrouter", lambda r: httpx.Response(200, json={"unexpected": True}))

    with pytest.raises(ChatError, match="no message content"):
        run(backend.complete("s", "u", 10))


def test_missing_key_is_rejected_with_the_right_variable_name():
    with pytest.raises(ChatError, match="GROQ_API_KEY is not set"):
        ChatBackend(provider="groq", model="m", api_key="")


def test_unknown_provider_is_rejected():
    with pytest.raises(ChatError, match="Unknown LLM provider"):
        ChatBackend(provider="mystery", model="m", api_key="k")


def test_missing_model_is_rejected():
    with pytest.raises(ChatError, match="No model configured"):
        ChatBackend(provider="groq", model="", api_key="k")


# --- Anthropic --------------------------------------------------------------

def test_anthropic_backend_joins_text_blocks():
    calls: dict = {}

    class FakeMessages:
        async def create(self, **kwargs):
            calls.update(kwargs)
            return SimpleNamespace(
                content=[
                    SimpleNamespace(type="text", text="Hello "),
                    SimpleNamespace(type="tool_use", text="ignored"),
                    SimpleNamespace(type="text", text="world"),
                ]
            )

    fake_client = SimpleNamespace(messages=FakeMessages())
    backend = ChatBackend(provider="anthropic", model="claude-sonnet-5-5", api_key="", anthropic_client=fake_client)

    text = run(backend.complete("sys", "hi", 100))

    assert text == "Hello world"
    assert calls["model"] == "claude-sonnet-5-5"
    assert calls["system"] == "sys"


# --- Planner / writer split -------------------------------------------------

class RecordingBackend:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls: list[int] = []

    async def complete(self, system: str, prompt: str, max_tokens: int) -> str:
        self.calls.append(max_tokens)
        return self.reply


def test_planner_backend_is_used_for_queries_and_coverage():
    planner = RecordingBackend('["q1", "q2"]')
    writer = RecordingBackend("report")
    llm = ResearchLLM(planner=planner, writer=writer)

    queries = run(llm.plan_queries("question", max_queries=4))
    assert queries == ["q1", "q2"]

    planner.reply = '{"sufficient": true, "follow_up_queries": []}'
    assessment = run(llm.assess_coverage("question", [], ["q1"], max_follow_ups=3))
    assert assessment == CoverageAssessment(sufficient=True, follow_up_queries=[])

    assert len(planner.calls) == 2
    assert writer.calls == []


def test_writer_backend_is_used_for_the_report():
    planner = RecordingBackend("[]")
    writer = RecordingBackend("  Final report.  ")
    llm = ResearchLLM(planner=planner, writer=writer)

    report = run(llm.write_report("question", [Source(title="A", url="https://a.example", snippet="s")]))

    assert report == "Final report."
    assert writer.calls == [4000]
    assert planner.calls == []


def test_chat_error_from_a_backend_surfaces_as_llm_error():
    class FailingBackend:
        async def complete(self, system, prompt, max_tokens):
            raise ChatError("groq request failed: boom")

    llm = ResearchLLM(planner=FailingBackend(), writer=RecordingBackend("x"))

    with pytest.raises(LLMError, match="groq request failed"):
        run(llm.plan_queries("q", max_queries=2))
