# parallaxxx

FastAPI backend for a research agent. You submit a research question, the agent
plans several web searches with Claude, gathers and de-duplicates the sources,
then writes a cited Markdown report.

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows (use source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt
cp .env.example .env            # then fill in ANTHROPIC_API_KEY and TAVILY_API_KEY
```

## Run

```bash
uvicorn app.main:app --reload
```

Interactive API docs are served at http://localhost:8000/docs.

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
