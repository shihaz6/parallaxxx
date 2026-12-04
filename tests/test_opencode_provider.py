"""Tests for the OpenCode Zen provider: request URL, auth header and model name."""

import asyncio
import json

import httpx

from app.agent.chat import ChatBackend


def test_opencode_request_goes_to_zen_with_bearer_key():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    backend = ChatBackend(
        provider="opencode",
        model="deepseek-v4.1-flash-free",
        api_key="test-key",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    text = asyncio.run(backend.complete("sys", "hi", 100))

    assert text == "ok"
    assert seen["url"] == "https://opencode.ai/zen/v1/chat/completions"
    assert seen["auth"] == "Bearer test-key"
    assert seen["body"]["model"] == "deepseek-v4.1-flash-free"


def test_opencode_without_a_key_is_rejected_at_startup():
    try:
        ChatBackend(provider="opencode", model="m", api_key="")
    except Exception as exc:  # ChatError; checked by message to avoid importing it twice
        assert "OPENCODE_API_KEY is not set" in str(exc)
        return
    raise AssertionError("expected an error when the key is missing")
