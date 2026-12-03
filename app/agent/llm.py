"""Model calls for the research agent: planning, coverage checks and report writing.

The planner and the writer each use their own ChatBackend, so the cheap
structured steps (query planning, coverage checks) can run on a different
model and provider from the report writer.
"""

import json
import re
from dataclasses import dataclass, field

from app.agent.chat import ChatBackend, ChatError
from app.schemas import Source


class LLMError(RuntimeError):
    """Raised when the model returns something the agent cannot use."""


@dataclass
class CoverageAssessment:
    """The model's judgement on whether the gathered sources answer the question."""

    sufficient: bool
    follow_up_queries: list[str] = field(default_factory=list)


PLANNER_SYSTEM = (
    "You plan web research. Given a research question, return a JSON array of "
    "distinct, specific web search queries that together would answer it. "
    "Return only the JSON array, with no other text."
)

COVERAGE_SYSTEM = (
    "You judge whether a set of web sources is enough to answer a research "
    "question. Return only a JSON object with two keys: \"sufficient\" (true or "
    "false) and \"follow_up_queries\" (an array of up to 3 new, specific search "
    "queries that would fill the gaps; empty when sufficient is true). Do not "
    "repeat queries that were already run."
)

WRITER_SYSTEM = (
    "You are a careful research analyst. Write a clear, well structured report "
    "in Markdown that answers the research question using ONLY the numbered "
    "sources provided. Cite sources inline as [1], [2], etc. If the sources do "
    "not cover something, say so instead of guessing. End with a 'Sources' list."
)


class ResearchLLM:
    """Planner and writer model calls for the research agent.

    `planner` runs query planning and coverage checks. `writer` writes the report.
    """

    def __init__(self, planner: ChatBackend, writer: ChatBackend) -> None:
        self._planner = planner
        self._writer = writer

    async def plan_queries(self, question: str, max_queries: int) -> list[str]:
        prompt = (
            f"Research question: {question}\n"
            f"Return at most {max_queries} search queries as a JSON array of strings."
        )
        text = await self._call(self._planner, PLANNER_SYSTEM, prompt, max_tokens=500)
        queries = _extract_json(text, "[", "]", list, "Planner")
        cleaned = _clean_queries(queries)
        if not cleaned:
            raise LLMError("Planner returned no usable search queries")
        return cleaned[:max_queries]

    async def assess_coverage(
        self,
        question: str,
        sources: list[Source],
        queries_run: list[str],
        max_follow_ups: int,
    ) -> CoverageAssessment:
        prompt = (
            f"Research question: {question}\n\n"
            f"Queries already run: {json.dumps(queries_run)}\n\n"
            # Excerpts only: the planner runs on providers with small request limits.
            f"Sources gathered so far:\n{_format_sources(sources, COVERAGE_EXCERPT_CHARS) or '(none)'}\n\n"
            f"Return at most {max_follow_ups} follow_up_queries."
        )
        text = await self._call(self._planner, COVERAGE_SYSTEM, prompt, max_tokens=500)
        data = _extract_json(text, "{", "}", dict, "Coverage check")

        sufficient = bool(data.get("sufficient", False))
        follow_ups = _clean_queries(data.get("follow_up_queries", []))
        already_run = {q.lower() for q in queries_run}
        follow_ups = [q for q in follow_ups if q.lower() not in already_run]
        return CoverageAssessment(
            sufficient=sufficient,
            follow_up_queries=follow_ups[:max_follow_ups],
        )

    async def write_report(self, question: str, sources: list[Source]) -> str:
        prompt = f"Research question: {question}\n\nSources:\n{_format_sources(sources)}"
        text = await self._call(self._writer, WRITER_SYSTEM, prompt, max_tokens=4000)
        return text.strip()

    @staticmethod
    async def _call(backend: ChatBackend, system: str, prompt: str, max_tokens: int) -> str:
        try:
            return await backend.complete(system, prompt, max_tokens)
        except ChatError as exc:
            raise LLMError(str(exc)) from exc


COVERAGE_EXCERPT_CHARS = 400


def _format_sources(sources: list[Source], max_chars: int | None = None) -> str:
    def body(source: Source) -> str:
        text = source.text
        return text if max_chars is None else text[:max_chars]

    return "\n\n".join(
        f"[{i}] {source.title}\nURL: {source.url}\n{body(source)}"
        for i, source in enumerate(sources, start=1)
    )


def _clean_queries(values: object) -> list[str]:
    if not isinstance(values, list):
        return []
    return [v.strip() for v in values if isinstance(v, str) and v.strip()]


def _extract_json(text: str, opener: str, closer: str, expected: type, label: str):
    """Parse model output as JSON of the expected type.

    The whole output is tried first. Only if that fails is the first
    `opener ... closer` span pulled out, to handle prose or code fences.
    """
    stripped = text.strip()
    try:
        value = json.loads(stripped)
    except json.JSONDecodeError:
        pattern = re.escape(opener) + r".*" + re.escape(closer)
        match = re.search(pattern, stripped, re.DOTALL)
        if not match:
            raise LLMError(f"{label} output did not contain JSON {expected.__name__}") from None
        try:
            value = json.loads(match.group(0))
        except json.JSONDecodeError as exc:
            raise LLMError(f"{label} output was not valid JSON: {exc}") from exc
    if not isinstance(value, expected):
        raise LLMError(f"{label} output was not a JSON {expected.__name__}")
    return value
