"""FastAPI dependency providers, wired from settings.

Routes depend on these functions, so tests can replace them with
`app.dependency_overrides` and never hit the real APIs.
"""

from functools import lru_cache

from redis import Redis

from app.agent.browser import BrowserFetcher
from app.agent.cache import CachingSearch, TTLCache
from app.agent.embeddings import CachingEmbedder, Embedder, VoyageEmbedder
from app.agent.speech import GroqSpeech
from app.agent.chat import ChatBackend
from app.agent.fetcher import PageFetcher
from app.agent.llm import ResearchLLM
from app.agent.runner import ResearchRunner
from app.agent.search import (
    GoogleCSESearch,
    SearchError,
    SearchProvider,
    SearXNGSearch,
    TavilySearch,
)
from app.config import get_settings
from app.ratelimit import SlidingWindowLimiter
from app.redis_backend import RedisSlidingWindowLimiter, RedisTTLCache
from app.store import JobStore, get_store


def _build_search_provider(settings) -> SearchProvider:
    provider = settings.search_provider.lower()
    if provider == "searxng":
        return SearXNGSearch(base_url=settings.searxng_url)
    if provider == "google_cse":
        return GoogleCSESearch(
            api_key=settings.google_cse_api_key,
            engine_id=settings.google_cse_id,
        )
    if provider == "tavily":
        return TavilySearch(api_key=settings.tavily_api_key)
    raise SearchError(f"Unknown SEARCH_PROVIDER {settings.search_provider!r}")


@lru_cache
def get_redis_client() -> Redis:
    return Redis.from_url(get_settings().redis_url)


def _ttl_cache(namespace: str, max_entries: int) -> TTLCache | RedisTTLCache:
    """A TTL cache in memory, or in Redis when REDIS_URL is set. Both have the same interface."""
    settings = get_settings()
    if settings.redis_url:
        return RedisTTLCache(get_redis_client(), settings.cache_ttl_seconds, namespace)
    return TTLCache(settings.cache_ttl_seconds, max_entries)


@lru_cache
def get_search_cache() -> TTLCache:
    return _ttl_cache("search", get_settings().cache_max_entries)


@lru_cache
def get_page_cache() -> TTLCache:
    return _ttl_cache("page", get_settings().cache_max_entries)


@lru_cache
def get_llm_cache() -> TTLCache:
    return _ttl_cache("llm", get_settings().cache_max_entries)


@lru_cache
def get_search_provider() -> SearchProvider:
    settings = get_settings()
    return CachingSearch(
        _build_search_provider(settings),
        get_search_cache(),
        provider_name=settings.search_provider.lower(),
    )


@lru_cache
def get_rate_limiter() -> SlidingWindowLimiter | RedisSlidingWindowLimiter:
    settings = get_settings()
    if settings.redis_url:
        return RedisSlidingWindowLimiter(
            get_redis_client(), settings.rate_limit_requests, settings.rate_limit_window_seconds
        )
    return SlidingWindowLimiter(settings.rate_limit_requests, settings.rate_limit_window_seconds)


def get_concurrency_limit() -> int:
    return get_settings().max_concurrent_jobs


def _api_key_for(provider: str, settings) -> str:
    return {
        "openrouter": settings.openrouter_api_key,
        "groq": settings.groq_api_key,
        "opencode": settings.opencode_api_key,
    }.get(provider.lower(), "")


@lru_cache
def get_llm() -> ResearchLLM:
    settings = get_settings()
    planner = ChatBackend(
        provider=settings.planner_provider,
        model=settings.planner_model,
        api_key=_api_key_for(settings.planner_provider, settings),
        cache=get_llm_cache(),
    )
    writer = ChatBackend(
        provider=settings.writer_provider,
        model=settings.writer_model,
        api_key=_api_key_for(settings.writer_provider, settings),
        cache=get_llm_cache(),
    )
    return ResearchLLM(
        planner=planner,
        writer=writer,
        max_writer_chars=settings.max_writer_chars,
    )


@lru_cache
def get_briefing_cache() -> TTLCache[str, bytes]:
    # Briefings are cached per job. Keep few entries: each one is an audio file.
    return _ttl_cache("briefing", 20)


@lru_cache
def get_speech() -> GroqSpeech | None:
    settings = get_settings()
    if not settings.groq_api_key:
        return None
    return GroqSpeech(api_key=settings.groq_api_key, model=settings.speech_model, voice=settings.speech_voice)


@lru_cache
def get_embedding_cache() -> TTLCache:
    return _ttl_cache("embedding", get_settings().cache_max_entries)


@lru_cache
def get_embedder() -> Embedder | None:
    settings = get_settings()
    if not settings.voyage_api_key:
        return None
    return CachingEmbedder(
        VoyageEmbedder(api_key=settings.voyage_api_key, model=settings.embedding_model),
        get_embedding_cache(),
    )


@lru_cache
def get_page_fetcher() -> PageFetcher:
    settings = get_settings()
    return PageFetcher(timeout_seconds=settings.page_fetch_timeout_seconds)


@lru_cache
def get_browser_fetcher() -> BrowserFetcher | None:
    settings = get_settings()
    if not settings.browser_fallback_enabled:
        return None
    return BrowserFetcher(
        timeout_seconds=settings.browser_timeout_seconds,
        executable_path=settings.browser_executable_path or None,
    )


def get_research_runner() -> ResearchRunner:
    settings = get_settings()
    return ResearchRunner(
        store=get_store(),
        search=get_search_provider(),
        llm=get_llm(),
        max_search_queries=settings.max_search_queries,
        max_results_per_query=settings.max_results_per_query,
        max_research_rounds=settings.max_research_rounds,
        page_fetcher=get_page_fetcher(),
        max_page_chars=settings.max_page_chars,
        browser_fetcher=get_browser_fetcher(),
        browser_min_chars=settings.browser_min_chars,
        max_report_revisions=settings.max_report_revisions,
        verify_reports=settings.verify_reports,
        build_claim_map=settings.build_claim_map,
        page_cache=get_page_cache(),
        max_document_chars=settings.max_document_chars,
        embedder=get_embedder(),
        max_sources=settings.max_sources_per_job,
        max_media_results=settings.max_media_results,
    )


def get_job_store() -> JobStore:
    return get_store()
