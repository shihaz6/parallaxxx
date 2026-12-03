"""FastAPI dependency providers, wired from settings.

Routes depend on these functions, so tests can replace them with
`app.dependency_overrides` and never hit the real APIs.
"""

from functools import lru_cache

from app.agent.llm import ResearchLLM
from app.agent.runner import ResearchRunner
from app.agent.search import SearchProvider, TavilySearch
from app.config import get_settings
from app.store import JobStore, get_store


@lru_cache
def get_search_provider() -> SearchProvider:
    return TavilySearch(api_key=get_settings().tavily_api_key)


@lru_cache
def get_llm() -> ResearchLLM:
    settings = get_settings()
    return ResearchLLM(api_key=settings.anthropic_api_key, model=settings.research_model)


def get_research_runner() -> ResearchRunner:
    settings = get_settings()
    return ResearchRunner(
        store=get_store(),
        search=get_search_provider(),
        llm=get_llm(),
        max_search_queries=settings.max_search_queries,
        max_results_per_query=settings.max_results_per_query,
    )


def get_job_store() -> JobStore:
    return get_store()
