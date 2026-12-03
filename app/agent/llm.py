"""Claude wrapper used by the research agent for planning and writing."""

import json
import re

from anthropic import AsyncAnthropic

from app.schemas import Source


class LLMError(RuntimeError):
    """Raised when the model returns something the agent cannot use."""


PLANNER_SYSTEM = (
    "You plan web research. Given a research question, return a JSON array of "
    "distinct, specific web search queries that together would answer it. "
    "Return only the JSON array, with no other text."
)

WRITER_SYSTEM = (
    "You are a careful research analyst. Write a clear, well structured report "
    "in Markdown that answers the research question using ONLY the numbered "
    "sources provided. Cite sources inline as [1], [2], etc. If the sources do "
    "not cover something, say so instead of guessing. End with a 'Sources' list."
)


class ResearchLLM:
    def __init__(self, api_key: str, model: str, client: AsyncAnthropic | None = None) -> None:
        if not api_key and client is None:
            raise LLMError("ANTHROPIC_API_KEY is not set")
        self._model = model
        self._client = client or AsyncAnthropic(api_key=api_key)

    async def _complete(self, system: str, prompt: str, max_tokens: int) -> str:
        message = await self._client.messages.create(
            model=self._model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        return "".join(block.text for block in message.content if block.type == "text")

    async def plan_queries(self, question: str, max_queries: int) -> list[str]:
        prompt = (
            f"Research question: {question}\n"
            f"Return at most {max_queries} search queries as a JSON array of strings."
        )
        text = await self._complete(PLANNER_SYSTEM, prompt, max_tokens=500)
        queries = _parse_json_array(text)
        cleaned = [q.strip() for q in queries if isinstance(q, str) and q.strip()]
        if not cleaned:
            raise LLMError("Planner returned no usable search queries")
        return cleaned[:max_queries]

    async def write_report(self, question: str, sources: list[Source]) -> str:
        numbered = "\n\n".join(
            f"[{i}] {source.title}\nURL: {source.url}\n{source.snippet}"
            for i, source in enumerate(sources, start=1)
        )
        prompt = f"Research question: {question}\n\nSources:\n{numbered}"
        return (await self._complete(WRITER_SYSTEM, prompt, max_tokens=4000)).strip()


def _parse_json_array(text: str) -> list:
    """Parse the planner output as a JSON array.

    The whole output is tried first. Only if that fails is the first
    bracketed span pulled out, to handle prose or code fences around the array.
    """
    stripped = text.strip()
    try:
        value = json.loads(stripped)
    except json.JSONDecodeError:
        match = re.search(r"\[.*\]", stripped, re.DOTALL)
        if not match:
            raise LLMError("Planner output did not contain a JSON array") from None
        try:
            value = json.loads(match.group(0))
        except json.JSONDecodeError as exc:
            raise LLMError(f"Planner output was not valid JSON: {exc}") from exc
    if not isinstance(value, list):
        raise LLMError("Planner output was not a JSON array")
    return value
