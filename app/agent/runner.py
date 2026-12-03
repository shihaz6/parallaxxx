"""Runs one research job end to end: plan, search, dedupe, write."""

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
    ) -> None:
        self._store = store
        self._search = search
        self._llm = llm
        self._max_queries = max_search_queries
        self._max_results = max_results_per_query

    async def run(self, job_id: str) -> ResearchJob:
        job = self._store.get(job_id)
        if job is None:
            raise KeyError(f"Unknown research job {job_id}")

        self._store.update(job_id, status=JobStatus.RUNNING)
        try:
            queries = await self._llm.plan_queries(job.query, self._max_queries)
            self._store.update(job_id, search_queries=queries)

            sources = await self._gather_sources(queries)
            if not sources:
                raise RuntimeError("No sources were found for this question")
            self._store.update(job_id, sources=sources)

            report = await self._llm.write_report(job.query, sources)
            return self._store.update(job_id, status=JobStatus.COMPLETED, report=report)
        except Exception as exc:  # the job should record any failure, not crash the worker
            logger.exception("Research job %s failed", job_id)
            return self._store.update(job_id, status=JobStatus.FAILED, error=str(exc))

    async def _gather_sources(self, queries: list[str]) -> list[Source]:
        results = await asyncio.gather(
            *(self._search.search(query, self._max_results) for query in queries),
            return_exceptions=True,
        )

        seen_urls: set[str] = set()
        sources: list[Source] = []
        for query, result in zip(queries, results):
            if isinstance(result, BaseException):
                # One failing query should not sink the whole job.
                logger.warning("Search for %r failed: %s", query, result)
                continue
            for source in result:
                if source.url not in seen_urls:
                    seen_urls.add(source.url)
                    sources.append(source)
        return sources
