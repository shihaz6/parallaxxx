"""Runs one research job end to end.

The loop:
1. Plan search queries for the question.
2. Search them in parallel and merge the new sources (de-duplicated by URL).
3. Fetch and clean the pages for sources not yet read in this job. A source
   whose page cannot be fetched or cleaned keeps its search snippet.
4. Ask the model whether the sources answer the question. If not, and rounds
   remain, search again using the follow-up queries it proposes.
5. Write the cited report from everything gathered.

The loop stops after `max_research_rounds` rounds at most.
"""

import asyncio
import logging

from app.agent.browser import BrowserFetcher
from app.agent.cache import TTLCache
from app.agent.cleaner import html_to_text, truncate
from app.agent.embeddings import Embedder, EmbeddingError
from app.agent.fetcher import PageFetcher
from app.agent.llm import LLMError, ResearchLLM
from app.agent.retrieval import cosine, select_relevant_passages
from app.agent.search import SearchProvider
from app.agent.youtube import video_id_from_url
from app.schemas import Claim, JobStatus, MediaItem, ResearchJob, Source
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
        page_fetcher: PageFetcher | None = None,
        max_page_chars: int = 6000,
        browser_fetcher: BrowserFetcher | None = None,
        browser_min_chars: int = 200,
        max_report_revisions: int = 2,
        verify_reports: bool = True,
        build_claim_map: bool = False,
        page_cache: TTLCache[str, str] | None = None,
        max_document_chars: int = 100_000,
        embedder: Embedder | None = None,
        max_sources: int = 30,
        max_media_results: int = 10,
    ) -> None:
        if max_report_revisions < 0:
            raise ValueError("max_report_revisions cannot be negative")
        self._max_media = max_media_results
        if max_sources < 1:
            raise ValueError("max_sources must be at least 1")
        self._max_sources = max_sources
        self._max_revisions = max_report_revisions
        self._max_document_chars = max_document_chars
        self._embedder = embedder
        self._verify_reports = verify_reports
        self._build_claim_map = build_claim_map
        self._page_cache = page_cache
        if max_research_rounds < 1:
            raise ValueError("max_research_rounds must be at least 1")
        self._store = store
        self._search = search
        self._llm = llm
        self._max_queries = max_search_queries
        self._max_results = max_results_per_query
        self._max_rounds = max_research_rounds
        self._fetcher = page_fetcher
        self._max_page_chars = max_page_chars
        self._browser = browser_fetcher
        self._browser_min_chars = browser_min_chars

    async def run(self, job_id: str) -> ResearchJob:
        job = self._store.get(job_id)
        if job is None:
            raise KeyError(f"Unknown research job {job_id}")

        self._store.update(job_id, status=JobStatus.RUNNING)
        # Image and video search runs alongside research and is collected once the report is done.
        # Images and videos go on the job for display only. They are never passed to a model.
        media_task = asyncio.create_task(self._find_media(job.query))
        try:
            sources = await self._research(job_id, job.query)
            if not sources:
                raise RuntimeError("No sources were found for this question")

            sources = await self._fit_for_writer(job.query, sources)
            report, verified, issues = await self._write_verified_report(job.query, sources)
            claims = await self._build_claims(job.query, sources, report)
            media = await media_task
            return self._store.update(
                job_id,
                status=JobStatus.COMPLETED,
                report=report,
                verified=verified,
                verification_issues=issues,
                claims=claims,
                media=media,
            )
        except Exception as exc:  # record any failure on the job instead of crashing the worker
            media_task.cancel()
            logger.exception("Research job %s failed", job_id)
            return self._store.update(job_id, status=JobStatus.FAILED, error=str(exc))

    async def _fit_for_writer(self, question: str, sources: list[Source]) -> list[Source]:
        """Shorten long documents to the passages most relevant to the question.

        Documents within the page limit are unchanged. With an embedder, the passages are
        chosen by similarity to the question. Without one, or if embedding fails, a long
        document keeps its opening text.
        """
        long_docs = {s.url: s.content for s in sources if len(s.content) > self._max_page_chars}
        if not long_docs:
            return sources

        excerpts: dict[str, str] = {}
        if self._embedder is not None:
            try:
                excerpts = await select_relevant_passages(
                    self._embedder, question, long_docs, self._max_page_chars
                )
            except EmbeddingError as exc:
                logger.warning("Embedding failed; keeping the opening of long documents: %s", exc)

        return [
            source.model_copy(
                update={
                    "content": excerpts.get(source.url)
                    or truncate(source.content, self._max_page_chars)
                }
            )
            if source.url in long_docs
            else source
            for source in sources
        ]

    async def _find_media(self, question: str) -> list[MediaItem]:
        """Image and video results for the question. A failed media search never fails the job."""
        search_media = getattr(self._search, "search_media", None)
        if self._max_media <= 0 or search_media is None:
            return []
        try:
            return await search_media(question, self._max_media)
        except Exception as exc:
            logger.warning("Media search failed; returning no images or videos: %s", exc)
            return []

    async def _build_claims(self, question: str, sources: list[Source], report: str) -> list[Claim]:
        """Build the claim map. A failure here keeps the report and leaves the map empty."""
        if not self._build_claim_map:
            return []
        try:
            return await self._llm.extract_claims(question, sources, report)
        except LLMError as exc:
            logger.warning("Claim map failed; keeping report without it: %s", exc)
            return []

    async def _write_verified_report(
        self, question: str, sources: list[Source]
    ) -> tuple[str, bool | None, list[str]]:
        """Write the report, then have the writer model check it against the sources.

        Unsupported claims trigger a rewrite, at most `max_report_revisions` times.
        Returns (report, verified, remaining_issues). `verified` is None when the
        checker itself failed, in which case the report is kept unchecked.
        """
        report = await self._llm.write_report(question, sources)
        if not self._verify_reports:
            return report, None, []
        issues: list[str] = []
        for attempt in range(self._max_revisions + 1):
            try:
                result = await self._llm.verify_report(question, sources, report)
            except LLMError as exc:
                logger.warning("Report verification failed; keeping report unchecked: %s", exc)
                return report, None, []
            if result.agrees:
                return report, True, []
            issues = result.issues
            if attempt == self._max_revisions:
                break
            logger.info("Verifier found %d unsupported claims; revising", len(issues))
            report = await self._llm.write_report(question, sources, revision_notes=issues)
        return report, False, issues

    async def _research(self, job_id: str, question: str) -> list[Source]:
        queries = await self._llm.plan_queries(question, self._max_queries)
        all_queries: list[str] = []
        sources: list[Source] = []
        fetched_urls: set[str] = set()

        for round_number in range(1, self._max_rounds + 1):
            all_queries.extend(queries)
            found = await self._gather_sources(queries)
            sources = _merge_sources(sources, found)
            sources = await self._rank_sources(question, sources)
            sources = await self._enrich_with_pages(sources, fetched_urls)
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

            try:
                assessment = await self._llm.assess_coverage(
                    question, sources, all_queries, self._max_queries
                )
            except LLMError as exc:
                # A failed coverage check should not sink the job: write from what we have.
                logger.warning("Coverage check failed; stopping the search loop: %s", exc)
                break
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

    async def _rank_sources(self, question: str, sources: list[Source]) -> list[Source]:
        """Keep the `max_sources` sources most relevant to the question, most relevant first.

        Relevance comes from embedding each source's title and snippet. Without an embedder,
        or if embedding fails, the first `max_sources` in search order are kept.
        """
        if self._embedder is None:
            return sources[: self._max_sources]

        texts = [f"{source.title}. {source.snippet}" for source in sources]
        try:
            vectors = await self._embedder.embed(texts, input_type="document")
            query_vector = (await self._embedder.embed([question], input_type="query"))[0]
        except EmbeddingError as exc:
            logger.warning("Embedding failed; ranking sources in search order: %s", exc)
            return sources[: self._max_sources]

        order = sorted(range(len(sources)), key=lambda i: cosine(vectors[i], query_vector), reverse=True)
        return [sources[i] for i in order[: self._max_sources]]

    async def _enrich_with_pages(
        self, sources: list[Source], fetched_urls: set[str]
    ) -> list[Source]:
        """Fetch and clean pages for sources not yet attempted in this job."""
        if self._fetcher is None:
            return sources

        to_fetch = [s.url for s in sources if s.url not in fetched_urls]
        if not to_fetch:
            return sources
        fetched_urls.update(to_fetch)
        publishers = await self._youtube_channels(to_fetch)

        # Pages read recently (in any job) come from the cache instead of being fetched again.
        cleaned: dict[str, str] = {}
        if self._page_cache is not None:
            for url in to_fetch:
                text = self._page_cache.get(url)
                if text:
                    cleaned[url] = text
        to_fetch = [url for url in to_fetch if url not in cleaned]
        if not to_fetch:
            return _with_page_data(sources, cleaned, publishers)

        pages = await self._fetcher.fetch_many(to_fetch)
        cleaned.update(
            {url: html_to_text(html, self._max_document_chars) for url, html in pages.items() if html}
        )

        # Pages with little readable text (JavaScript-rendered, or blocked) get a browser attempt.
        thin = [url for url in to_fetch if len(cleaned.get(url, "")) < self._browser_min_chars]
        if self._browser is not None and thin:
            rendered = await self._browser.fetch_many(thin)
            for url, html in rendered.items():
                if not html:
                    continue
                text = html_to_text(html, self._max_document_chars)
                if len(text) > len(cleaned.get(url, "")):
                    cleaned[url] = text

        if self._page_cache is not None:
            for url in to_fetch:
                if cleaned.get(url):
                    self._page_cache.set(url, cleaned[url])

        return _with_page_data(sources, cleaned, publishers)

    async def _youtube_channels(self, urls: list[str]) -> dict[str, str]:
        """Channel names for the YouTube videos among `urls`. Videos with an unknown channel are left out."""
        videos = [url for url in urls if video_id_from_url(url) is not None]
        names = await asyncio.gather(*(self._fetcher.youtube_channel(url) for url in videos))
        return {url: name for url, name in zip(videos, names) if name}


def _with_page_data(
    sources: list[Source], cleaned: dict[str, str], publishers: dict[str, str]
) -> list[Source]:
    """Attach cleaned page text and known publishers to sources. Others keep their snippet."""
    updated = []
    for source in sources:
        update: dict[str, str] = {}
        if cleaned.get(source.url):
            update["content"] = cleaned[source.url]
        if publishers.get(source.url):
            update["publisher"] = publishers[source.url]
        updated.append(source.model_copy(update=update) if update else source)
    return updated


def _merge_sources(existing: list[Source], new: list[Source]) -> list[Source]:
    """Append sources whose URL has not been seen yet, keeping the original order."""
    seen = {source.url for source in existing}
    merged = list(existing)
    for source in new:
        if source.url not in seen:
            seen.add(source.url)
            merged.append(source)
    return merged
