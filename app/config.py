"""Application settings loaded from environment variables and .env."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Each research step has its own provider and model.
    # Providers: "openrouter" or "groq".
    # Planner: query planning and coverage checks (structured, short outputs).
    planner_provider: str = "groq"
    planner_model: str = "openai/gpt-oss-120b"
    # Writer: the final cited report.
    writer_provider: str = "openrouter"
    writer_model: str = "deepseek/deepseek-v4.1-flash"

    openrouter_api_key: str = ""
    groq_api_key: str = ""
    opencode_api_key: str = ""

    # Search provider: "searxng" (self-hosted), "google_cse" or "tavily"
    search_provider: str = "searxng"
    searxng_url: str = ""
    google_cse_api_key: str = ""
    google_cse_id: str = ""
    tavily_api_key: str = ""

    max_search_queries: int = 4
    max_results_per_query: int = 5
    max_research_rounds: int = 3
    # How many times the report may be rewritten after the verifier finds unsupported claims
    max_report_revisions: int = 2
    # Checks the report against its sources. Each check adds writer-model calls per job.
    # Set VERIFY_REPORTS=false to turn it off and save those calls.
    verify_reports: bool = True
    # Splits the report into claims with confidence scores. Runs on the planner, so it adds no paid writer call
    build_claim_map: bool = False

    # Page fetching: cleaned text is capped per page; fetches time out after this many seconds
    max_page_chars: int = 6000
    page_fetch_timeout_seconds: float = 10.0
    # Total characters of source text sent to the writer. 0 sends every source in full.
    # Free Groq models reject a single request over 8,000 tokens, so set this to
    # about 10,000 when the writer runs on Groq.
    max_writer_chars: int = 0
    # Longest text kept per document before selecting passages. Longer documents are
    # shortened to the passages most relevant to the question (needs VOYAGE_API_KEY).
    max_document_chars: int = 100_000

    # Audio briefing: the report read aloud through Groq's Orpheus speech model (uses GROQ_API_KEY).
    # Groq bills per character, so the briefing is capped to keep each one cheap.
    speech_model: str = "canopylabs/orpheus-v1-english"
    speech_voice: str = "troy"
    briefing_max_chars: int = 3000
    # Most sources kept per job. With embeddings, the ones most relevant to the question are kept.
    max_sources_per_job: int = 30
    # Image and video results returned per job (each type separately). They are shown in the output only.
    max_media_results: int = 10

    # Voyage AI embeddings. Without a key, long documents keep their opening text.
    voyage_api_key: str = ""
    embedding_model: str = "voyage-3.5"

    # Headless browser fallback for pages the plain fetch cannot read
    browser_fallback_enabled: bool = True
    # Pages with fewer cleaned characters than this are retried in the browser
    browser_min_chars: int = 200
    browser_timeout_seconds: float = 15.0
    # Optional path to a Chromium executable. Empty means use Playwright's bundled build.
    browser_executable_path: str = ""

    # Caching: search results, page text and model replies are reused for this many seconds.
    # 0 turns caching off. Each cache holds at most cache_max_entries entries.
    cache_ttl_seconds: int = 3600
    cache_max_entries: int = 500
    # Optional Redis server (e.g. redis://localhost:6379/0). When set, the caches and the
    # rate limiter are shared through Redis, so several server processes see the same data.
    # Empty keeps everything in process memory. Values are pickled: only use a Redis server
    # that nothing but this application can write to.
    redis_url: str = ""

    # Rate limit on POST /api/research: at most rate_limit_requests per client address in each
    # window. 0 turns the limit off.
    rate_limit_requests: int = 10
    rate_limit_window_seconds: int = 60
    # How many research jobs may be queued or running at once. 0 means no limit.
    max_concurrent_jobs: int = 3
    # Most jobs kept in memory. The oldest finished jobs are dropped when the limit is reached.
    max_stored_jobs: int = 500
    # When set, every research endpoint requires this value in the X-API-Key header.
    # Empty means no authentication, which is only safe on a machine you control.
    # It is the same as an API_KEYS entry named "default".
    api_key: str = ""
    # Per-user keys as comma-separated name:key pairs, e.g. alice:key1,bob:key2.
    # Each user sees only the jobs they created. Empty (with API_KEY empty) means no authentication.
    api_keys: str = ""

    cors_origins: str = "http://localhost:3000,http://localhost:5173"

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


def parse_api_keys(api_keys: str, legacy_key: str = "") -> dict[str, str]:
    """Map user names to API keys from `name:key,name:key` and the legacy API_KEY.

    The legacy key is named "default". If API_KEYS already lists that same key value,
    the user keeps the name from API_KEYS. Raises ValueError on malformed entries,
    duplicate names, or a "default" name that clashes with API_KEY. Error messages never
    include the key values.
    """
    keys: dict[str, str] = {}
    for entry in api_keys.split(","):
        entry = entry.strip()
        if not entry:
            continue
        name, separator, key = entry.partition(":")
        name, key = name.strip(), key.strip()
        if not separator or not name or not key:
            raise ValueError("API_KEYS entries must look like name:key")
        if name in keys:
            raise ValueError(f"API_KEYS lists the name {name!r} more than once")
        keys[name] = key
    if legacy_key and legacy_key not in keys.values():
        if "default" in keys:
            raise ValueError("API_KEYS uses the name 'default', which API_KEY also uses")
        keys["default"] = legacy_key
    return keys


@lru_cache
def get_settings() -> Settings:
    return Settings()
