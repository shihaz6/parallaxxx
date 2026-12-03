"""Application settings loaded from environment variables and .env."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # LLM provider: "anthropic" (direct) or "openrouter" (OpenAI-compatible gateway)
    llm_provider: str = "anthropic"
    anthropic_api_key: str = ""
    research_model: str = "claude-sonnet-5-5"

    openrouter_api_key: str = ""
    openrouter_model: str = "deepseek/deepseek-v4.1-flash"

    # Search provider: "searxng" (self-hosted), "google_cse" or "tavily"
    search_provider: str = "searxng"
    searxng_url: str = ""
    google_cse_api_key: str = ""
    google_cse_id: str = ""
    tavily_api_key: str = ""

    max_search_queries: int = 4
    max_results_per_query: int = 5
    max_research_rounds: int = 3

    # Page fetching: cleaned text is capped per page; fetches time out after this many seconds
    max_page_chars: int = 6000
    page_fetch_timeout_seconds: float = 10.0

    # Headless browser fallback for pages the plain fetch cannot read
    browser_fallback_enabled: bool = True
    # Pages with fewer cleaned characters than this are retried in the browser
    browser_min_chars: int = 200
    browser_timeout_seconds: float = 15.0
    # Optional path to a Chromium executable. Empty means use Playwright's bundled build.
    browser_executable_path: str = ""

    cors_origins: str = "http://localhost:3000,http://localhost:5173"

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
