# parallaxxx

FastAPI backend and React UI for a research agent. You submit a research question and the agent:

1. Plans several web searches with a planner model (Groq by default).
2. Runs them on your self-hosted SearXNG instance, ranks the sources by relevance with Voyage embeddings, and fetches each page. HTML is cleaned to its main text, PDFs and YouTube captions are read as sources, and a page that fails to load keeps its search snippet.
3. Asks the planner whether the sources answer the question. If not, it runs follow-up searches, for at most 3 rounds.
4. Writes a cited Markdown report with the writer model (OpenRouter by default), then builds a claim map, and collects image and video results.

The full documentation, covering every setting, endpoint and module, is in [`docs/DOCUMENTATION.md`](docs/DOCUMENTATION.md).

## How it works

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

The solid arrows are the path of a normal job. Dotted arrows are optional or failure
paths. Image and video results are stored on the job for display. They never go to a
model.

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows (use source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt
cp .env.example .env            # then fill in OPENROUTER_API_KEY and GROQ_API_KEY
```

## Run

```bash
uvicorn app.main:app --reload
```

Interactive API docs are served at http://localhost:8000/docs.

The UI is in `UI Interface/`. Run `npm install` and `npm run dev` there. It proxies `/api` to the backend.

## API

| Method | Path                    | Description                                      |
| ------ | ----------------------- | ------------------------------------------------ |
| GET    | `/health`               | Liveness check                                   |
| POST   | `/api/research`         | Start a research job (returns `202` immediately) |
| GET    | `/api/research`         | List jobs, newest first                          |
| GET    | `/api/research/{id}`    | Get a job with its status, sources and report   |

Create a job:

```bash
curl -X POST http://localhost:8000/api/research \
  -H "Content-Type: application/json" \
  -d '{"query": "How do vector databases handle filtering?"}'
```

Poll `GET /api/research/{id}` until `status` is `completed` or `failed`.

## Tests

```bash
pytest
```

Tests use fake search and LLM clients, so they run offline and need no API keys.

## Notes

- Jobs are stored in memory and are lost when the server restarts. The store is
  behind `app/store.py`, so it can be replaced with a database.
- Settings are read from environment variables or `.env`. See `.env.example`.
- Search defaults to SearXNG (`SEARCH_PROVIDER=searxng`, set `SEARXNG_URL`). The
  instance must allow JSON output: add `json` under `search.formats` in its
  `settings.yml`, or the search fails with a clear error.
- Google Programmable Search (`google_cse`) and Tavily (`tavily`) are still
  available by setting `SEARCH_PROVIDER`.
- PDF sources (government statements, court filings, think-tank reports, papers)
  are read as well as HTML. The first 30 pages of each PDF are used, up to 20 MB.
  Scanned PDFs without a text layer, and encrypted PDFs that need a password, fall
  back to the search snippet.
- YouTube videos (watch, youtu.be, shorts and embed links) are read through their
  captions. The text is labelled with the publishing channel, so a report can show
  how different broadcasters and creators frame the same event. Videos without
  captions fall back to the search snippet.
- Long documents (over `MAX_DOCUMENT_CHARS`, default 100,000 characters) are
  embedded with Voyage AI (`VOYAGE_API_KEY`). The passages closest to the question
  are sent to the model, up to the normal per-source limit. Without a key, long
  documents keep their opening text. Only documents longer than the per-source
  limit are embedded, so most jobs make no embedding calls.
- Search results are ranked by relevance to the question with Voyage embeddings
  before any page is fetched. Only the `MAX_SOURCES_PER_JOB` most relevant (default
  30) are kept and fetched. Without a Voyage key, the first results in search order
  are kept.
- Image and video results for the question are returned with each job (up to
  `MAX_MEDIA_RESULTS` of each type, default 10) and shown in the Sources tab.
  They are never sent to a model. Safe search is requested as off
  (`safesearch=0`); no date or language filters are applied.
- Search results, page text and model replies are cached in memory for
  `CACHE_TTL_SECONDS` (default 1 hour), so a repeated question costs far fewer
  calls. Set it to 0 to turn caching off. Without Redis (below), caches are lost on restart.
- Optional shared Redis: set `REDIS_URL` and the caches and the rate limiter are kept
  in Redis instead of memory, so several server processes share them. Entries still
  expire after `CACHE_TTL_SECONDS`. Values are pickled, so use a Redis server that only
  this app can write to. This path is tested only with fakeredis; it has not been run
  against a live Redis server.
- Rate limits: `POST /api/research` allows `RATE_LIMIT_REQUESTS` per client address
  per `RATE_LIMIT_WINDOW_SECONDS`, and at most `MAX_CONCURRENT_JOBS` jobs can be
  queued or running at once. Both answer with `429`. Without `REDIS_URL`, limits are
  per process: they reset on restart and do not apply across several server instances.
- Page fetching refuses URLs that resolve to private, loopback, link-local or
  otherwise non-public addresses, including every redirect hop and every request
  the browser fallback makes. This stops the agent reaching internal services.
  Limitation: a host's DNS answer could change between the check and the request.
- The job store keeps at most `MAX_STORED_JOBS` jobs (default 500). When full, the
  oldest finished jobs are dropped. Running jobs are never dropped.
- Audio briefing: `GET /api/research/{id}/briefing.wav` reads a finished report aloud
  with Groq's speech model (uses `GROQ_API_KEY`). The text is cut to `BRIEFING_MAX_CHARS`
  (default 3000) at sentence boundaries, split into pieces Groq accepts (200 characters
  each), and joined into one WAV file. It is generated on first request and cached. The
  Report tab has a Listen button. Groq bills per character.
- Set `API_KEY` to require an `X-API-Key` header on `/api/research` endpoints. The UI
  sends it when `VITE_API_KEY` is set in `UI Interface/.env`. `/health` stays open.
- Per-user keys: `API_KEYS` takes comma-separated `name:key` pairs (for example
  `alice:key1,bob:key2`). Each key identifies its user, and a user sees only the jobs
  they created. Other users' jobs return `404`, the same as unknown ids. `API_KEY`
  still works and counts as the user `default`. With neither set, there is no check
  and every job is visible.
- Transient failures (rate limits, 5xx responses, dropped connections) from the
  model and search providers are retried up to 3 times with backoff.
- Pages that plain HTTP cannot read well (JavaScript-rendered, blocked, or with
  under `BROWSER_MIN_CHARS` of text) are retried in headless Chromium through
  Playwright. Install the browsers once with:
  `playwright install chromium chromium-headless-shell`
  If Chromium is missing, the fallback is turned off with a log warning and
  pages use plain fetching and snippets. Set `BROWSER_FALLBACK_ENABLED=false` to disable it.
- Each research step picks its own provider and model. The planner (query
  planning and coverage checks) defaults to Groq `openai/gpt-oss-120b`, set with
  `PLANNER_PROVIDER` and `PLANNER_MODEL`. The writer defaults to OpenRouter
  `deepseek/deepseek-v4.1-flash`, set with `WRITER_PROVIDER` and `WRITER_MODEL`.
  Providers are `openrouter`, `groq` or `opencode`, and each needs its matching
  `*_API_KEY`. The OpenRouter DeepSeek model is paid, not free.
- If the planner refuses a question or returns no usable queries, the question
  itself is used as the search query, so the job still runs.
- `MAX_WRITER_CHARS` caps the total source text sent to the writer (default 0,
  no cap). Free Groq models reject a single request over 8,000 tokens, so set it
  to about 10,000 when the writer runs on Groq.
- Pages are fetched only over HTTP(S) and only when they return HTML. Each page
  has a timeout (`PAGE_FETCH_TIMEOUT_SECONDS`) and its cleaned text is capped at
  `MAX_PAGE_CHARS`. Page text is used for the report and is not returned by the API.
- The research loop is capped by `MAX_RESEARCH_ROUNDS` (default 3). Each job
  reports how many rounds it used in the `rounds` field.
