"""Chat model backends. Each research step (planner, writer) gets its own backend.

Supported providers are OpenAI-compatible endpoints:
- openrouter: OpenRouter (many hosted models, e.g. DeepSeek)
- groq:       Groq (e.g. openai/gpt-oss-120b)
- opencode:   OpenCode Zen (e.g. deepseek-v4.1-flash-free)
"""

import hashlib
import json

import httpx

from app.agent.cache import TTLCache
from app.agent.retry import send_with_retry

PROVIDERS = ("openrouter", "groq", "opencode")

OPENAI_COMPATIBLE_BASE_URLS = {
    "openrouter": "https://openrouter.ai/api/v1",
    "groq": "https://api.groq.com/openai/v1",
    "opencode": "https://opencode.ai/zen/v1",
}

API_KEY_NAMES = {
    "openrouter": "OPENROUTER_API_KEY",
    "groq": "GROQ_API_KEY",
    "opencode": "OPENCODE_API_KEY",
}


class ChatError(RuntimeError):
    """Raised when a model call fails or returns no usable content."""


def provider_extra_body(provider: str) -> dict:
    """Request options that stop reasoning models from spending the output budget on hidden reasoning.

    Reasoning models share max_tokens between reasoning and the answer, so a small
    budget can leave the answer empty. These research steps don't need reasoning.
    """
    if provider == "openrouter":
        return {"reasoning": {"enabled": False}}
    if provider == "groq":
        return {"reasoning_effort": "low"}
    return {}


class ChatBackend:
    def __init__(
        self,
        provider: str,
        model: str,
        api_key: str,
        http_client: httpx.AsyncClient | None = None,
        cache: TTLCache[str, str] | None = None,
    ) -> None:
        provider = provider.lower()
        if provider not in PROVIDERS:
            raise ChatError(f"Unknown LLM provider {provider!r}")
        if not model:
            raise ChatError(f"No model configured for provider {provider!r}")
        if not api_key and http_client is None:
            raise ChatError(f"{API_KEY_NAMES[provider]} is not set")

        self.provider = provider
        self.model = model
        self._api_key = api_key
        self._http = http_client or httpx.AsyncClient(timeout=120.0)
        self._cache = cache

    async def complete(self, system: str, prompt: str, max_tokens: int) -> str:
        if self._cache is None or not self._cache.enabled:
            return await self._complete_openai_compatible(system, prompt, max_tokens)
        # Key on a digest of the whole call, so the cache does not hold full prompts.
        digest = hashlib.sha256(
            json.dumps([self.provider, self.model, system, prompt, max_tokens]).encode("utf-8")
        ).hexdigest()
        cached = self._cache.get(digest)
        if cached is not None:
            return cached
        text = await self._complete_openai_compatible(system, prompt, max_tokens)
        if text:
            self._cache.set(digest, text)
        return text

    async def _complete_openai_compatible(self, system: str, prompt: str, max_tokens: int) -> str:
        url = OPENAI_COMPATIBLE_BASE_URLS[self.provider] + "/chat/completions"
        body = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            **provider_extra_body(self.provider),
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        try:
            response = await send_with_retry(
                lambda: self._http.post(url, headers=headers, json=body)
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ChatError(f"{self.provider} request failed: {exc}") from exc

        try:
            content = response.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ChatError(f"{self.provider} response had no message content") from exc
        return content or ""
