"""Runs one research job end to end.

The loop:
1. Plan search queries for the question.
2. Search them in parallel and merge the new sources (de-duplicated by URL).
3. Ask the model whether the sources answer the question. If not, and rounds
   remain, search again using the follow-up queries it proposes.
4. Write the cited report from everything gathered.

The loop stops after `max_research_rounds` rounds at most.
"""

import asyncio
import logging

from app.agent.llm import ResearchLLM
from app.agent.search import SearchProvider
from app.schemas import JobStatus, ResearchJob, Source
from app.store import JobStore

logger = logging.getLogger(__name__)


class ResearchRunner:
    def __init__(
        self,
        store: JobStore,
        search: SearchProvider,
        llm: ResearchLLM,
        max_search_queries: int,
        max_results_per_query: int,
        max_research_rounds: int,
    ) -> None:
        if max_research_rounds < 1:
            raise ValueError("max_research_rounds must be at least 1")
        self._store = store
        self._search = search
        self._llm = llm
        self._max_queries = max_search_queries
        self._max_results = max_results_per_query
        self._max_rounds = max_research_rounds

    async def run(self, job_id: str) -> ResearchJob:
        job = self._store.get(job_id)
        if job is None:
            raise KeyError(f"Unknown research job {job_id}")

        self._store.update(job_id, status=JobStatus.RUNNING)
        try:
            sources = await self._research(job_id, job.query)
            if not sources:
                raise RuntimeError("No sources were found for this question")

            report = await self._llm.write_report(job.query, sources)
            return self._store.update(job_id, status=JobStatus.COMPLETED, report=report)
        except Exception as exc:  # record any failure on the job instead of crashing the worker
            logger.exception("Research job %s failed", job_id)
            return self._store.update(job_id, status=JobStatus.FAILED, error=str(exc))

    async def _research(self, job_id: str, question: str) -> list[Source]:
        queries = await self._llm.plan_queries(question, self._max_queries)
        all_queries: list[str] = []
        sources: list[Source] = []

        for round_number in range(1, self._max_rounds + 1):
            all_queries.extend(queries)
            found = await self._gather_sources(queries)
            sources = _merge_sources(sources, found)
            self._store.update(
                job_id,
                rounds=round_number,
                search_queries=list(all_queries),
                sources=sources,
            )
            logger.info(
                "Job %s round %d: %d queries, %d total sources",
                job_id,
                round_number,
                len(queries),
                len(sources),
            )

            if round_number == self._max_rounds:
                break

            assessment = await self._llm.assess_coverage(
                question, sources, all_queries, self._max_queries
            )
            # "Sufficient" only counts once there is something to write from.
            if (assessment.sufficient and sources) or not assessment.follow_up_queries:
                break
            queries = assessment.follow_up_queries

        return sources

    async def _gather_sources(self, queries: list[str]) -> list[Source]:
        results = await asyncio.gather(
            *(self._search.search(query, self._max_results) for query in queries),
            return_exceptions=True,
        )

        found: list[Source] = []
        for query, result in zip(queries, results):
            if isinstance(result, BaseException):
                # One failing query should not sink the whole job.
                logger.warning("Search for %r failed: %s", query, result)
                continue
            found.extend(result)
        return found


def _merge_sources(existing: list[Source], new: list[Source]) -> list[Source]:
    """Append sources whose URL has not been seen yet, keeping the original order."""
    seen = {source.url for source in existing}
    merged = list(existing)
    for source in new:
        if source.url not in seen:
            seen.add(source.url)
            merged.append(source)
    return merged
