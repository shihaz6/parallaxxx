"""Chat model backends. Each research step (planner, writer) gets its own backend.

Supported providers:
- anthropic:  Anthropic Messages API (Claude models)
- openrouter: OpenRouter's OpenAI-compatible endpoint (many hosted models)
- groq:       Groq's OpenAI-compatible endpoint (e.g. openai/gpt-oss-120b)
"""

import httpx
from anthropic import AsyncAnthropic

PROVIDERS = ("anthropic", "openrouter", "groq")

OPENAI_COMPATIBLE_BASE_URLS = {
    "openrouter": "https://openrouter.ai/api/v1",
    "groq": "https://api.groq.com/openai/v1",
}

API_KEY_NAMES = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "groq": "GROQ_API_KEY",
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
        anthropic_client: AsyncAnthropic | None = None,
    ) -> None:
        provider = provider.lower()
        if provider not in PROVIDERS:
            raise ChatError(f"Unknown LLM provider {provider!r}")
        if not model:
            raise ChatError(f"No model configured for provider {provider!r}")
        if not api_key and anthropic_client is None and http_client is None:
            raise ChatError(f"{API_KEY_NAMES[provider]} is not set")

        self.provider = provider
        self.model = model
        self._api_key = api_key
        self._anthropic = None
        self._http = http_client
        if provider == "anthropic":
            self._anthropic = anthropic_client or AsyncAnthropic(api_key=api_key)
        elif self._http is None:
            self._http = httpx.AsyncClient(timeout=120.0)

    async def complete(self, system: str, prompt: str, max_tokens: int) -> str:
        if self.provider == "anthropic":
            return await self._complete_anthropic(system, prompt, max_tokens)
        return await self._complete_openai_compatible(system, prompt, max_tokens)

    async def _complete_anthropic(self, system: str, prompt: str, max_tokens: int) -> str:
        message = await self._anthropic.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        return "".join(block.text for block in message.content if block.type == "text")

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
        try:
            response = await self._http.post(
                url,
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                json=body,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ChatError(f"{self.provider} request failed: {exc}") from exc

        try:
            content = response.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ChatError(f"{self.provider} response had no message content") from exc
        return content or ""
