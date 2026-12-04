"""Model calls for the research agent: planning, coverage checks and report writing.

The planner and the writer each use their own ChatBackend, so the cheap
structured steps (query planning, coverage checks) can run on a different
model and provider from the report writer.
"""

import json
import logging
import re
from dataclasses import dataclass, field

from app.agent.chat import ChatBackend, ChatError
from app.schemas import Claim, Source

logger = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """Raised when the model returns something the agent cannot use."""


@dataclass
class CoverageAssessment:
    """The model's judgement on whether the gathered sources answer the question."""

    sufficient: bool
    follow_up_queries: list[str] = field(default_factory=list)


@dataclass
class VerificationResult:
    """The writer model's check of a report against its sources."""

    agrees: bool
    issues: list[str] = field(default_factory=list)


VERIFIER_SYSTEM = (
    "You are a strict fact checker. Compare a report against the numbered sources. "
    "A claim agrees only if a source explicitly supports it. Return only a JSON object."
)

PLANNER_SYSTEM = (
    "You plan web research. Given a research question, return a JSON array of "
    "distinct, specific web search queries that together would answer it. "
    "Return only the JSON array, with no other text."
)

COVERAGE_SYSTEM = (
    "You judge whether a set of web sources is enough to answer a research "
    "question. Return only a JSON object with two keys: \"sufficient\" (true or "
    "false) and \"follow_up_queries\" (an array of up to 4 new, specific search "
    "queries that would fill the gaps; empty when sufficient is true). Do not "
    "repeat queries that were already run."
)

CLAIMS_SYSTEM = (
    "You list the factual claims in a report and judge each one against numbered "
    "sources. For each claim give a confidence from 0 to 1 that the sources support "
    "it (1 when a source states it directly, 0 when none does) and the numbers of the "
    "supporting sources. Return only a JSON array of objects with the keys \"claim\", "
    "\"confidence\" and \"sources\"."
)

MAX_CLAIMS = 30
# Characters of each source sent to the planner for the claim map.
CLAIM_EXCERPT_CHARS = 600

# A refusing model may still return valid JSON, for example ["refused"]. Treat
# these as no queries so the question itself is searched instead.
_REFUSAL_WORDS = frozenset({"refused", "refusal", "refuse", "cannot", "can't", "sorry", "unable"})
_REFUSAL_PREFIXES = (
    "i'm sorry",
    "i am sorry",
    "i can't",
    "i cannot",
    "i won't",
    "i will not",
    "unable to",
)


def _is_refusal_query(query: str) -> bool:
    text = query.strip().lower()
    return text in _REFUSAL_WORDS or text.startswith(_REFUSAL_PREFIXES)


WRITER_SYSTEM = (
    "You are a careful research analyst. Write a clear, well structured report "
    "in Markdown that answers the research question using ONLY the numbered "
    "sources provided. Every factual sentence must cite at least one source "
    "inline using bracketed numbers, for example [1] or [2, 3]. If the sources "
    "do not cover something, say so instead of guessing. Do not write a separate "
    "numbered list of sources; the sources are shown alongside the report."
)


class ResearchLLM:
    """Planner and writer model calls for the research agent.

    `planner` runs query planning and coverage checks. `writer` writes the report.
    """

    def __init__(
        self,
        planner: ChatBackend,
        writer: ChatBackend,
        max_writer_chars: int = 0,
    ) -> None:
        self._planner = planner
        self._writer = writer
        self._max_writer_chars = max_writer_chars

    async def plan_queries(self, question: str, max_queries: int) -> list[str]:
        prompt = (
            f"Research question: {question}\n"
            f"Return at most {max_queries} search queries as a JSON array of strings."
        )
        text = await self._call(self._planner, PLANNER_SYSTEM, prompt, max_tokens=500)
        try:
            queries = _extract_json(text, "[", "]", list, "Planner")
        except LLMError:
            # A refusal or malformed reply should not fail the job. Searching the
            # question directly still gives the writer something to work from.
            queries = []
        cleaned = [q for q in _clean_queries(queries) if not _is_refusal_query(q)]
        if not cleaned:
            fallback = question.strip()
            if fallback:
                logger.warning("Planner returned no usable queries; searching the question directly")
                return [fallback]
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
        follow_ups = [
            q for q in _clean_queries(data.get("follow_up_queries", [])) if not _is_refusal_query(q)
        ]
        already_run = {q.lower() for q in queries_run}
        follow_ups = [q for q in follow_ups if q.lower() not in already_run]
        return CoverageAssessment(
            sufficient=sufficient,
            follow_up_queries=follow_ups[:max_follow_ups],
        )

    async def write_report(
        self,
        question: str,
        sources: list[Source],
        revision_notes: list[str] | None = None,
    ) -> str:
        prompt = (
            f"Research question: {question}\n\n"
            f"Sources:\n{_format_sources(sources, total_chars=self._max_writer_chars)}"
        )
        if revision_notes:
            notes = "\n".join(f"- {note}" for note in revision_notes)
            prompt += (
                "\n\nA reviewer found these claims that the sources do not support. "
                f"Rewrite the report so it only states what the sources support:\n{notes}"
            )
        text = await self._call(self._writer, WRITER_SYSTEM, prompt, max_tokens=4000)
        return text.strip()

    async def extract_claims(
        self, question: str, sources: list[Source], report: str
    ) -> list[Claim]:
        """Split the report into claims, each with a confidence score and its supporting sources.

        Runs on the planner, not the writer, so it costs no paid writer call. The planner
        gets source excerpts only, because its provider has small request limits.
        """
        prompt = (
            f"Research question: {question}\n\n"
            f"Sources:\n{_format_sources(sources, CLAIM_EXCERPT_CHARS)}\n\n"
            f"Report:\n{report}\n\n"
            "List the factual claims in the report. Return only a JSON array of objects: "
            "{\"claim\": text, \"confidence\": number from 0 to 1, \"sources\": [source numbers]}."
        )
        # Up to MAX_CLAIMS claim objects with their source numbers need more room than a short reply.
        text = await self._call(self._planner, CLAIMS_SYSTEM, prompt, max_tokens=4000)
        try:
            items = _extract_json(text, "[", "]", list, "Claim map")
        except LLMError:
            # One malformed claim (for example an unescaped quote) should not lose the whole map.
            items = _salvage_objects(text)
            if not items:
                raise
        return _claims_from_items(items, source_count=len(sources))

    async def verify_report(
        self, question: str, sources: list[Source], report: str
    ) -> VerificationResult:
        """Ask the writer model whether every claim in the report agrees with the sources."""
        prompt = (
            f"Research question: {question}\n\n"
            f"Sources:\n{_format_sources(sources, total_chars=self._max_writer_chars)}\n\n"
            f"Report:\n{report}\n\n"
            "Check each factual claim in the report against the sources. Return only a JSON "
            "object: {\"agrees\": true or false, \"issues\": [short descriptions of any claim "
            "the sources do not support or contradict]}. Use an empty issues array when it agrees."
        )
        text = await self._call(self._writer, VERIFIER_SYSTEM, prompt, max_tokens=1500)
        data = _extract_json(text, "{", "}", dict, "Verifier")
        issues = _clean_queries(data.get("issues", []))
        agrees = bool(data.get("agrees", False)) and not issues
        return VerificationResult(agrees=agrees, issues=issues)

    @staticmethod
    async def _call(backend: ChatBackend, system: str, prompt: str, max_tokens: int) -> str:
        try:
            return await backend.complete(system, prompt, max_tokens)
        except ChatError as exc:
            raise LLMError(str(exc)) from exc


COVERAGE_EXCERPT_CHARS = 400


def _format_sources(
    sources: list[Source],
    max_chars: int | None = None,
    total_chars: int = 0,
) -> str:
    """Format sources for a prompt. `total_chars` splits a character budget evenly across sources."""
    if total_chars and sources:
        max_chars = max(1, total_chars // len(sources))

    def body(source: Source) -> str:
        text = source.text
        return text if max_chars is None else text[:max_chars]

    return "\n\n".join(
        f"[{i}] {source.title}\nURL: {source.url}\n{body(source)}"
        for i, source in enumerate(sources, start=1)
    )


def _salvage_objects(text: str) -> list[dict]:
    """Return each complete JSON object in `text`, skipping any that do not parse."""
    decoder = json.JSONDecoder()
    objects: list[dict] = []
    index = text.find("{")
    while index != -1:
        try:
            value, end = decoder.raw_decode(text, index)
        except json.JSONDecodeError:
            index = text.find("{", index + 1)
            continue
        if isinstance(value, dict):
            objects.append(value)
        index = text.find("{", end)
    return objects


def _claims_from_items(items: list, source_count: int) -> list[Claim]:
    """Keep well-formed claim objects. Bad items are skipped, not fatal."""
    claims: list[Claim] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        text = item.get("claim")
        confidence = item.get("confidence")
        if not isinstance(text, str) or not text.strip():
            continue
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            continue
        numbers = item.get("sources", [])
        if not isinstance(numbers, list):
            numbers = []
        cited = sorted(
            {n for n in numbers if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= source_count}
        )
        claims.append(
            Claim(
                text=text.strip(),
                confidence=min(1.0, max(0.0, float(confidence))),
                sources=cited,
            )
        )
        if len(claims) == MAX_CLAIMS:
            break
    return claims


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
