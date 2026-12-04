# Parallax documentation

This document describes everything the project does: the research pipeline, each
module, every API endpoint and setting, the UI, the tests, the limits, and what is not
built yet. The README covers setup and a short overview; this file is the reference.

- [1. What the system does](#1-what-the-system-does)
- [2. Architecture](#2-architecture)
- [3. The research pipeline, step by step](#3-the-research-pipeline-step-by-step)
- [4. Models and providers](#4-models-and-providers)
- [5. Sources](#5-sources)
- [6. Outputs](#6-outputs)
- [7. API reference](#7-api-reference)
- [8. Jobs, statuses and limits](#8-jobs-statuses-and-limits)
- [9. Caching](#9-caching)
- [10. Reliability](#10-reliability)
- [11. Security](#11-security)
- [12. Settings reference](#12-settings-reference)
- [13. Module reference](#13-module-reference)
- [14. The UI](#14-the-ui)
- [15. Tests](#15-tests)
- [16. Running it](#16-running-it)
- [17. Costs](#17-costs)
- [18. Known limits and gaps](#18-known-limits-and-gaps)

---

## 1. What the system does

Parallax takes a research question and returns a cited Markdown report, built only
from web sources it found and read. Along with the report it returns the sources, a
claim map (optional), image and video results, and an audio briefing on request.

Each job runs in the background. The client creates a job, then polls it until it is
`completed` or `failed`.

## 2. Architecture

The backend is a FastAPI app. The UI is a React app that talks to it over HTTP. There
is no database. Jobs live in process memory. Caches and rate-limit counters live in
process memory too, or in Redis when `REDIS_URL` is set.

```mermaid
flowchart TD
    UI["React UI<br/>Report · Sources · Claim map"] -->|"POST /api/research"| API["FastAPI router<br/>API key · rate limit · concurrency cap"]
    API --> Store[("In-memory job store")]
    API -->|"background task"| Runner["ResearchRunner"]
    Runner -->|"plan queries, coverage check, claim map"| Planner["Planner model<br/>Groq gpt-oss-120b"]
    Runner --> Search["Search<br/>SearXNG (cached)"]
    Search -->|"web results"| Rank["Rank by relevance<br/>Voyage embeddings (cached)"]
    Rank --> Fetch["Page reader"]
    Fetch --> Plain["HTTP fetch<br/>HTML · PDF · YouTube captions"]
    Fetch -->|"thin page"| Browser["Headless Chromium<br/>fallback"]
    Fetch -.->|"blocked: private address"| Guard["URL guard"]
    Plain --> Pages[("Page text cache")]
    Runner -->|"long documents: best passages"| Embed["Voyage embeddings"]
    Runner -->|"report from sources"| Writer["Writer model<br/>OpenRouter DeepSeek"]
    Runner -.->|"optional check"| Writer
    Runner -->|"image and video search"| Media["SearXNG image and video categories"]
    Runner -->|"results"| Store
    UI -->|"GET /api/research/id"| API
    UI -->|"Listen"| Speech["Groq speech<br/>audio briefing"]
```

Solid arrows are the normal path of a job. Dotted arrows are optional steps or
failure paths.

## 3. The research pipeline, step by step

The job runner (`app/agent/runner.py`) runs these steps in order:

1. **Plan queries.** The planner model turns the question into search queries
   (up to `MAX_SEARCH_QUERIES`). If it refuses or returns nothing usable, the
   question itself is used as the query.
2. **Search.** The queries run in parallel on the search provider, up to
   `MAX_RESULTS_PER_QUERY` results each. Results are merged, and duplicate URLs are
   dropped.
3. **Rank.** Each source's title and snippet are embedded with Voyage and compared
   with the question. The `MAX_SOURCES_PER_JOB` most relevant sources are kept. Without
   a Voyage key, the first results in search order are kept.
4. **Read pages.** Each new source's page is fetched and cleaned to text. Pages with
   little text are retried in a headless browser. A source whose page cannot be read
   keeps its search snippet. Fetched text is cached.
5. **Coverage check.** The planner judges whether the sources answer the question. If
   not, it proposes follow-up queries, and the loop repeats. The loop stops after
   `MAX_RESEARCH_ROUNDS` rounds (default 3), or when the check says the sources are
   sufficient. A failed coverage check ends the loop early, and the job continues with
   what it has.
6. **Fit for the writer.** Documents longer than `MAX_PAGE_CHARS` are shortened to the
   passages closest to the question, chosen by embedding similarity. Without an
   embedder, they keep their opening text.
7. **Write the report.** The writer model writes a cited Markdown report from the
   sources. Each source is numbered, and the report cites those numbers.
8. **Verify.** On by default. The writer checks each claim against the sources, and
   each check adds writer-model calls per job. Unsupported claims trigger a rewrite, up
   to `MAX_REPORT_REVISIONS` times. Set `VERIFY_REPORTS=false` to skip this step.
9. **Claim map (optional).** When `BUILD_CLAIM_MAP=true`, the planner splits the report
   into claims, each with a confidence score and the sources that support it. This
   runs on the planner, so it adds no writer call. Off by default.
10. **Media.** Image and video search results are collected. This runs in parallel
    with steps 1 to 9. A failure here does not fail the job.
11. **Complete.** The report, sources, claims, media and verification result are stored
    on the job, and the status becomes `completed`.

Any unexpected failure in steps 1 to 7 sets the status to `failed` with an error
message. Failures in steps 8 to 10 leave the report in place and skip the optional part.

## 4. Models and providers

Each step uses its own model and provider. Providers are `openrouter`, `groq` and
`opencode`, and each needs its matching `*_API_KEY`.

| Role | Default | Used for |
| --- | --- | --- |
| Planner | Groq `openai/gpt-oss-120b` | Search queries, coverage check, claim map |
| Writer | OpenRouter `deepseek/deepseek-v4.1-flash` | Report writing, verification (if on) |
| Embeddings | Voyage `voyage-3.5` | Source ranking and long-document passages |
| Speech | Groq `canopylabs/orpheus-v1-english`, voice `troy` | Audio briefing |

If a provider key is missing, that step cannot run. Embeddings are optional: without a
Voyage key the search-order fallback is used. Speech is optional: without a Groq key
the briefing endpoint returns `503`.

## 5. Sources

### Search providers

Selected with `SEARCH_PROVIDER`.

- **`searxng` (default).** A self-hosted SearXNG instance, queried through its JSON API
  at `SEARXNG_URL`. The instance must list `json` under `search.formats`. It also
  provides image and video results.
- **`google_cse`.** Google Programmable Search. Needs `GOOGLE_CSE_API_KEY` and
  `GOOGLE_CSE_ID`. Returns at most 10 results per call. No media results.
- **`tavily`.** Tavily search. Needs `TAVILY_API_KEY`. No media results.

### Page types

- **HTML.** Fetched over HTTP, cleaned to main text with BeautifulSoup. Responses are
  capped at 2 MB.
- **PDF.** Text is extracted with pypdf. The first 30 pages are used
  (a constructor default in `PageFetcher`, not a setting), and files up to 20 MB are read. Scanned PDFs without a
  text layer are not read (no OCR). Encrypted PDFs that need a password are not read.
- **YouTube.** Watch, `youtu.be`, shorts, embed and live links are read through their
  captions with `youtube-transcript-api`. English is preferred, then any other
  language. Each transcript is labelled `Channel: <name>.` using the channel name from
  YouTube's public oEmbed data. Videos with no captions fall back to the snippet. This
  uses YouTube's caption data without an official API key, so it is best effort.
- **Other.** Anything that is neither HTML nor PDF (for example an image or a zip file)
  is skipped, and the snippet is used.

### Browser fallback

Pages with fewer than `BROWSER_MIN_CHARS` characters after plain fetching are retried in
headless Chromium through Playwright. Images, fonts, media and stylesheets are blocked.
Every browser request passes the URL guard (section 11). If Chromium is not installed,
the fallback is switched off, a warning is logged, and the job carries on.

### Long documents and passages

Text longer than `MAX_PAGE_CHARS` (default 6,000) is split into overlapping chunks of
1,200 characters with 150 characters of overlap. Each document keeps at most 150 chunks.
The chunks are embedded, and the ones closest to the question are kept, up to the
per-source limit, in their original order. The whole document is stored up to
`MAX_DOCUMENT_CHARS` (default 100,000) before chunking.

## 6. Outputs

A completed job carries these fields (see `app/schemas.py`):

- **`report`.** The Markdown report with numbered citations.
- **`sources`.** Each has `title`, `url` and `snippet`. The page text is not returned.
- **`claims`.** Present when the claim map is on. Each has `text`, `confidence`
  (0 to 1) and `sources` (the 1-based source numbers that support it). At most 30
  claims.
- **`verified` and `verification_issues`.** `verified` is `null` when verification was
  not run or the checker failed, `true` when every claim is supported, and `false` when
  issues remain. `verification_issues` lists the unsupported claims.
- **`media`.** Image and video results. Each has `kind` (`image` or `video`), `title`,
  `url` (the page it is on), `thumbnail_url` and `engine`. Up to `MAX_MEDIA_RESULTS`
  of each kind.
- **`search_queries`, `rounds`.** The queries used and the number of research rounds.
- **Audio briefing.** Not stored on the job. It is generated on request (section 7).

## 7. API reference

Interactive docs are served at `/docs` on the backend.

| Method | Path | Purpose | Responses |
| --- | --- | --- | --- |
| GET | `/health` | Liveness check. Not behind the API key. | `200` |
| POST | `/api/research` | Start a job. Body: `{"query": "..."}`. | `202` job; `429` rate limit or too many jobs; `401` bad key |
| GET | `/api/research` | List jobs, newest first (summaries). | `200`; `401` |
| GET | `/api/research/{id}` | Get one job. | `200`; `404` unknown; `401` |
| GET | `/api/research/{id}/briefing.wav` | Audio briefing of the report, as WAV. | `200` `audio/wav`; `404` unknown; `409` report not ready; `503` no Groq key; `502` speech failed; `401` |

A `429` from POST includes a `Retry-After` header when the rate limit is the cause.

With per-user keys (`API_KEYS`), the list, get and briefing endpoints return only the
jobs the caller created. Another user's job gets the same `404` as an unknown id.

## 8. Jobs, statuses and limits

- **Statuses.** `pending` (queued), `running`, `completed`, `failed`.
- **Concurrency.** At most `MAX_CONCURRENT_JOBS` jobs can be pending or running. A new
  job over that limit gets `429`. `0` means no limit.
- **Rate limit.** `POST /api/research` allows `RATE_LIMIT_REQUESTS` per client address
  in each `RATE_LIMIT_WINDOW_SECONDS` window. `0` turns it off.
- **Store size.** At most `MAX_STORED_JOBS` jobs (default 500). When full, the oldest
  finished jobs are dropped. Running jobs are never dropped.
- **Persistence.** None for jobs: they are lost on restart. The store sits behind
  `app/store.py`, so it can be swapped for a database. Caches and rate-limit counters
  are lost on restart unless `REDIS_URL` is set (section 9).

## 9. Caching

All caches are in-memory LRU caches with a time-to-live. `CACHE_TTL_SECONDS=0` turns
them all off.

| Cache | Key | Holds | Max entries |
| --- | --- | --- | --- |
| Search | provider, query (lowercased), result count | search results (empty results are not cached) | `CACHE_MAX_ENTRIES` |
| Page text | URL | cleaned page text | `CACHE_MAX_ENTRIES` |
| Model replies | SHA-256 of the request | planner and writer replies | `CACHE_MAX_ENTRIES` |
| Embeddings | input type, SHA-256 of the text | embedding vectors | `CACHE_MAX_ENTRIES` |
| Audio briefing | job ID | WAV bytes | 20 |

By default these caches are in process memory. Set `REDIS_URL` to keep them in Redis,
so several server processes share them. The same keys and TTLs apply. Redis expires
entries itself, so `CACHE_MAX_ENTRIES` does not limit the Redis caches; set a Redis
memory limit and eviction policy on the server instead. Values are stored with pickle,
so only use a Redis server that nothing but this app can write to.

*Not verified:* the Redis path is tested only with fakeredis (an in-process stand-in).
It has not been run against a live Redis server.

Within one job, a source embedded in round 1 is a cache hit in round 2, so the ranking
step does not re-embed earlier sources when caching is on.

Image and video results are not cached.

## 10. Reliability

- **Retries.** Model, search, embedding and speech calls retry up to 3 times on `429`,
  `500`, `502`, `503`, `504` and dropped connections. Backoff starts at 1 second and
  doubles, capped at 30 seconds. A numeric `Retry-After` header is honoured.
- **Failing sources.** A failed search query is logged and skipped. A failed page keeps
  its snippet.
- **Planner and coverage.** A failed coverage check ends the research loop early. A
  planner that returns no queries falls back to the question as the query.
- **Writer.** A failed report write fails the job, since there is nothing to return.
- **Verification and claim map.** Failures here keep the report and leave the optional
  output empty.
- **Media.** A failed media search returns an empty list. The job still completes.
- **Malformed JSON.** Claim and coverage replies that are not valid JSON are repaired
  where possible. Individual claims that cannot be read are dropped, and the rest are
  kept.

## 11. Security

- **Private addresses.** Page fetching refuses URLs that resolve to loopback, private,
  link-local (including the cloud metadata address `169.254.169.254`), multicast,
  reserved or otherwise non-public addresses. The check runs before each request and
  each redirect hop, and for every browser request (`app/agent/urlguard.py`). Only
  `http` and `https` are fetched.
  *Limitation:* the check and the connection each resolve the host, so a DNS answer that
  changes in between can still get through (DNS rebinding).
- **API key.** Optional. When `API_KEY` or `API_KEYS` is set, every `/api/research`
  endpoint requires the `X-API-Key` header. Each configured key is compared in
  constant time. `/health` stays open. The UI sends the key when `VITE_API_KEY` is
  set. An empty `API_KEY` and empty `API_KEYS` mean no authentication.
- **Per-user access.** `API_KEYS` lists `name:key` pairs. The key identifies the
  caller, and each job records its creator as `owner`. Owners are internal: `owner` is
  not in API responses. List, get and briefing return only the caller's own jobs, and
  another user's job returns `404`, so job ids are not revealed. A key that matches no
  entry gets `401`. `API_KEY` works alongside `API_KEYS` as the user `default`. If the
  same key value appears in both, the named user from `API_KEYS` is used. With no keys
  configured, every job is visible and `owner` is empty.
  *Limitation:* keys are set in the environment, so adding or revoking a user needs a
  restart. Rate limits and the concurrency cap still count all users together.
- **Secrets.** Keys live in `.env`, which is git-ignored. `.env.example` has empty
  values only.
- **Media safety.** Safe search is requested as off (`safesearch=0`) for image and
  video results, and no date or language filters are applied. Results are shown as
  SearXNG returns them. The app does not filter sexual or explicit content, and it does
  not refuse queries about named people.
- **No authentication by default.** A server reachable by people you do not trust needs
  `API_KEY` set.
- **Keys shared in chat.** Some keys were pasted into a chat session during development.
  They should be rotated.

## 12. Settings reference

All settings come from environment variables or `.env` (`app/config.py`). Defaults are
shown. `.env.example` lists the common ones.

### Providers and models

| Setting | Default | Notes |
| --- | --- | --- |
| `PLANNER_PROVIDER` | `groq` | `openrouter`, `groq` or `opencode` |
| `PLANNER_MODEL` | `openai/gpt-oss-120b` | |
| `WRITER_PROVIDER` | `openrouter` | |
| `WRITER_MODEL` | `deepseek/deepseek-v4.1-flash` | |
| `OPENROUTER_API_KEY` | empty | |
| `GROQ_API_KEY` | empty | Also used for speech |
| `OPENCODE_API_KEY` | empty | |
| `VOYAGE_API_KEY` | empty | Embeddings. Empty disables them |
| `EMBEDDING_MODEL` | `voyage-3.5` | |
| `SPEECH_MODEL` | `canopylabs/orpheus-v1-english` | |
| `SPEECH_VOICE` | `troy` | |

### Search

| Setting | Default | Notes |
| --- | --- | --- |
| `SEARCH_PROVIDER` | `searxng` | `searxng`, `google_cse` or `tavily` |
| `SEARXNG_URL` | empty | Base URL, without `/search` |
| `GOOGLE_CSE_API_KEY`, `GOOGLE_CSE_ID` | empty | |
| `TAVILY_API_KEY` | empty | |
| `MAX_SEARCH_QUERIES` | 4 | Queries per round |
| `MAX_RESULTS_PER_QUERY` | 5 | |
| `MAX_RESEARCH_ROUNDS` | 3 | At least 1 |
| `MAX_SOURCES_PER_JOB` | 30 | |
| `MAX_MEDIA_RESULTS` | 10 | Per type (images and videos) |

### Pages and documents

| Setting | Default | Notes |
| --- | --- | --- |
| `MAX_PAGE_CHARS` | 6000 | Text per source sent to the writer |
| `PAGE_FETCH_TIMEOUT_SECONDS` | 10.0 | |
| `MAX_DOCUMENT_CHARS` | 100000 | Longest text kept before passage selection |
| `MAX_WRITER_CHARS` | 0 | Total source text sent to the writer. 0 means no cap |
| `BROWSER_FALLBACK_ENABLED` | true | |
| `BROWSER_MIN_CHARS` | 200 | Pages with less text are retried in the browser |
| `BROWSER_TIMEOUT_SECONDS` | 15.0 | |
| `BROWSER_EXECUTABLE_PATH` | empty | Optional Chromium path |

### Report

| Setting | Default | Notes |
| --- | --- | --- |
| `VERIFY_REPORTS` | true | Adds writer-model calls per job. `false` turns it off |
| `MAX_REPORT_REVISIONS` | 2 | Rewrites after failed verification |
| `BUILD_CLAIM_MAP` | false | Runs on the planner |
| `BRIEFING_MAX_CHARS` | 3000 | Audio briefing length cap |

### Limits and storage

| Setting | Default | Notes |
| --- | --- | --- |
| `CACHE_TTL_SECONDS` | 3600 | 0 turns caching off |
| `CACHE_MAX_ENTRIES` | 500 | Per cache (in memory only) |
| `REDIS_URL` | empty | Redis server for the caches and the rate limiter, e.g. `redis://localhost:6379/0`. Empty keeps them in memory. Tested with fakeredis only |
| `RATE_LIMIT_REQUESTS` | 10 | Per client per window. 0 turns it off |
| `RATE_LIMIT_WINDOW_SECONDS` | 60 | |
| `MAX_CONCURRENT_JOBS` | 3 | Pending or running jobs. 0 means no cap |
| `MAX_STORED_JOBS` | 500 | |

### Access

| Setting | Default | Notes |
| --- | --- | --- |
| `API_KEY` | empty | Empty means no authentication. Same as an `API_KEYS` entry named `default` |
| `API_KEYS` | empty | Comma-separated `name:key` pairs, e.g. `alice:key1,bob:key2`. Each user sees only their own jobs |
| `CORS_ORIGINS` | `http://localhost:3000,http://localhost:5173` | Comma-separated |

### UI build settings

| Variable | Where | Notes |
| --- | --- | --- |
| `VITE_API_BASE_URL` | `UI Interface/.env` | Backend origin when not proxied |
| `VITE_API_KEY` | `UI Interface/.env` | Must match `API_KEY` |
| `API_PROXY_TARGET` | environment | Dev proxy target. Defaults to `http://localhost:8000` |

## 13. Module reference

### `app/`

- **`main.py`.** Creates the FastAPI app, sets CORS, and serves `/health`.
- **`config.py`.** All settings (section 12).
- **`dependencies.py`.** Builds and caches the shared services: search, LLM, embedder,
  speech, fetchers, caches, limiter and runner.
- **`schemas.py`.** Request and response models: `ResearchJob`, `Source`, `Claim`,
  `MediaItem`, job status.
- **`store.py`.** The in-memory job store, with the size limit.
- **`ratelimit.py`.** A sliding-window limiter per client address.
- **`redis_backend.py`.** The Redis versions of the TTL cache and the limiter, used
  when `REDIS_URL` is set.
- **`auth.py`.** The optional API key check. It returns the caller's user name, or
  `None` when no keys are configured.
- **`routers/research.py`.** The research endpoints.

### `app/agent/`

- **`runner.py`.** The job pipeline (section 3).
- **`llm.py`.** Planner and writer prompts, query planning, coverage checks, report
  writing, verification, and claim extraction, with JSON repair.
- **`chat.py`.** OpenAI-compatible chat client for OpenRouter, Groq and OpenCode, with
  reply caching.
- **`search.py`.** SearXNG, Google Programmable Search and Tavily clients, plus image
  and video search for SearXNG.
- **`cache.py`.** The TTL cache and the caching wrapper around search.
- **`fetcher.py`.** Page fetching for HTML, PDF and YouTube, with size and page limits.
- **`cleaner.py`.** HTML to text, and truncation.
- **`browser.py`.** Headless Chromium fallback for pages plain fetching cannot read.
- **`urlguard.py`.** The private-address check for fetches and browser requests.
- **`youtube.py`.** YouTube link recognition and caption retrieval.
- **`embeddings.py`.** The Voyage client, and the caching wrapper.
- **`retrieval.py`.** Chunking, cosine similarity, and passage selection.
- **`speech.py`.** The Groq speech client, text preparation for speech, splitting, and
  WAV joining.
- **`retry.py`.** Retry with backoff for transient HTTP failures.

### `UI Interface/`

- **`src/App.tsx`.** The workspace: the question form, job list, and the Report,
  Sources and Claim map tabs. It also holds the verification notice and the audio
  briefing player.
- **`src/api.ts`.** The API client and types. Adds the API key header when configured.
- **`vite.config.ts`.** Dev and preview server. Proxies `/api` and `/health` to the
  backend.

## 14. The UI

- **Workspace.** A sidebar lists recent questions and their status. The main area has
  the question form and the selected job.
- **Report tab.** The verification notice (when verification ran), the audio briefing
  control, and the report as rendered Markdown.
- **Sources tab.** The numbered source list with links, then the image and video results
  as a grid with thumbnails.
- **Claim map tab.** Each claim with a confidence bar: Strong at 0.75 and above,
  Partial at 0.4 and above, Weak below that.
- **Polling.** The UI polls the job until it finishes.
- **Build.** `npm run build` (or `pnpm build`) runs the type check and the production
  build. `npm run dev` starts the dev server.

The UI has no automated tests and has not been checked in a browser for layout.

## 15. Tests

Run with `pytest` from the project root. The suite uses fake search, LLM, embedding
and HTTP clients, so it needs no API keys and no network.

Current result: 274 passed, 1 skipped. The skipped test is the browser test, which needs
a working Chromium.

| File | Covers |
| --- | --- |
| `test_research_api.py` | Job endpoints, validation, rate limit, concurrency limit |
| `test_research_loop.py` | Research rounds, coverage stop conditions |
| `test_runner_pages.py` | Page reading, snippet fallback, page cache |
| `test_runner_browser.py` | Browser fallback for thin pages |
| `test_claim_map.py` | Claim extraction, malformed JSON recovery |
| `test_report_verification.py` | Verification and revision loop |
| `test_source_ranking.py` | Relevance ranking of sources |
| `test_long_documents.py` | Passage selection for long documents |
| `test_embeddings.py` | Voyage client, batching, validation |
| `test_media.py` | Image and video results, and that they never reach the models |
| `test_briefing.py` | Speech text, splitting, WAV joining, briefing endpoint |
| `test_fetcher.py`, `test_pdf.py` | Page and PDF fetching |
| `test_youtube.py` | YouTube link recognition and caption sources |
| `test_browser.py` | Browser fallback setup |
| `test_hardening.py` | Private-address checks, store limit, API key |
| `test_access.py` | Per-user job access, unknown keys, open mode, legacy `API_KEY`, `API_KEYS` parsing |
| `test_cache.py`, `test_optimizations.py` | TTL cache, embedding cache, active job count |
| `test_retry.py` | Retry and backoff |
| `test_ratelimit.py` | Rate limiter |
| `test_redis_backend.py` | Redis cache and limiter against fakeredis, expiry, TTL 0, `REDIS_URL` wiring |
| `test_searxng_search.py`, `test_providers.py` | Search providers and error handling, YouTube caption lookup, job store |
| `test_chat_backends.py`, `test_opencode_provider.py` | Chat providers |
| `test_llm_parsing.py`, `test_cleaner.py` | Model reply parsing, HTML cleaning |

## 16. Running it

1. Install Python dependencies: `pip install -r requirements.txt`. To run the tests, also
   install `pip install -r requirements-dev.txt` (fakeredis, used by the Redis tests).
2. Copy `.env.example` to `.env` and fill in at least the keys for the providers you use.
3. Run SearXNG with JSON output enabled, and set `SEARXNG_URL`.
4. Optional: `playwright install chromium chromium-headless-shell` for the browser fallback.
5. Start the backend: `uvicorn app.main:app --port 8000`.
6. Start the UI from `UI Interface/`: `npm install`, then `npm run dev`.

Set `BUILD_CLAIM_MAP=true` to include the claim map. It is off by default.

## 17. Costs

Per job, with the default models:

- **Writer (OpenRouter DeepSeek).** About 45,000 input tokens at the worst case (30
  sources of 6,000 characters each), and up to 4,000 output tokens. Roughly $0.003 per
  job at the prices checked, and up to $0.004 when the report hits its output cap. Real
  jobs are usually cheaper, since many pages are shorter than the cap.
- **Planner (Groq).** Queries, coverage checks and the claim map. Groq free-tier limits
  apply; see section 18.
- **Embeddings (Voyage).** Source titles and snippets, the question, and long-document
  passages. Repeat embeddings are served from the cache.
- **Speech (Groq).** Billed per character. Orpheus English is listed at $22 per million
  characters. A full 3,000-character briefing costs about $0.07 at that rate, but the
  account limits block it (section 18).

Prices come from the provider pages when they were checked, and they can change.

## 18. Known limits and gaps

**Account limits**

- **Audio briefing.** The Groq Orpheus English model is limited to 10 requests per
  minute, 100 requests per day and 3,600 tokens per day on this account. A full briefing
  needs about 20 requests, so Listen fails with a 429 from Groq. Options: shorten the
  briefing, upgrade the Groq plan, or use another speech provider.
- **Planner.** Groq free-tier limits can slow or stop planning under heavy use.

**Content**

- **No safe-search filter on media.** Image and video results come back as SearXNG
  returns them, with safe search off, and the app does not refuse sexual or explicit
  queries about named people. This is a known gap. The app should either filter media
  or refuse those queries.
- **Scanned PDFs.** Not read. There is no OCR.
- **YouTube.** Uses YouTube's caption data without an official key. It can be blocked
  or change. Videos without captions are not transcribed.
- **Captions only.** Audio and video are not transcribed, so a press conference without
  captions contributes only its snippet.

**Architecture**

- **Memory only.** Jobs are lost on restart and are not shared between server processes.
  Caches and rate-limit counters are shared only when `REDIS_URL` is set (section 9).
  The Redis path has been tested only with fakeredis, not a live Redis server.
- **DNS rebinding.** The private-address check and the connection resolve the host
  separately (section 11).
- **Coverage loop.** The planner judges coverage, and an LLM can be wrong about whether
  the sources are enough.
- **Ranking cost.** A source that is new in a round is still embedded in that round.

**Not verified**

- The UI has not been checked in a browser.
- The browser fallback is tested with fakes; the real Chromium path is skipped in the
  suite.
- The end-to-end job with verification on and the claim map on has been run, but not
  every combination of settings.
- Speed gains from the optimizations have not been measured against a baseline.
- The Redis cache and rate limiter have been tested only with fakeredis. No live Redis
  server was available, so they have not been run against one.
- Redis calls are synchronous, so with `REDIS_URL` set, cache reads in async code block
  the event loop for each network round trip.

**Other open items**

- The UI has no automated tests.
- Per-user keys are static. They come from `API_KEYS` in the environment, with no
  accounts, key rotation or key management UI (section 11).
- Verification status is only shown when verification is on.
