"""Research job endpoints.

POST starts a job in the background and returns immediately. Clients poll
GET /api/research/{id} until the status is `completed` or `failed`.

POST is rate limited per client address, and the number of jobs queued or
running at once is capped. Both limits answer with 429.
"""

import math

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status

from app.agent.runner import ResearchRunner
from app.agent.speech import GroqSpeech, SpeechError
from app.agent.cache import TTLCache
from app.auth import require_api_key
from app.config import get_settings
from app.dependencies import (
    get_briefing_cache,
    get_concurrency_limit,
    get_job_store,
    get_rate_limiter,
    get_research_runner,
    get_speech,
)
from app.ratelimit import SlidingWindowLimiter
from app.schemas import JobStatus, ResearchJob, ResearchJobSummary, ResearchRequest
from app.store import JobStore

router = APIRouter(prefix="/api/research", tags=["research"], dependencies=[Depends(require_api_key)])


def can_see(job: ResearchJob, caller: str | None) -> bool:
    """With no keys configured (caller is None) every job is visible. Otherwise only the owner sees it."""
    return caller is None or job.owner == caller


def enforce_rate_limit(
    http_request: Request,
    limiter: SlidingWindowLimiter = Depends(get_rate_limiter),
) -> None:
    client = http_request.client.host if http_request.client else "unknown"
    wait = limiter.check(client)
    if wait is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many research requests. Try again shortly.",
            headers={"Retry-After": str(max(1, math.ceil(wait)))},
        )


@router.post(
    "",
    response_model=ResearchJob,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(enforce_rate_limit)],
)
async def create_research_job(
    request: ResearchRequest,
    background_tasks: BackgroundTasks,
    store: JobStore = Depends(get_job_store),
    runner: ResearchRunner = Depends(get_research_runner),
    concurrency_limit: int = Depends(get_concurrency_limit),
    caller: str | None = Depends(require_api_key),
) -> ResearchJob:
    if concurrency_limit and store.count_active() >= concurrency_limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many research jobs are running. Try again when one finishes.",
        )
    job = store.create(request.query.strip(), owner=caller)
    background_tasks.add_task(runner.run, job.id)
    return job


@router.get("", response_model=list[ResearchJobSummary])
def list_research_jobs(
    store: JobStore = Depends(get_job_store),
    caller: str | None = Depends(require_api_key),
) -> list[ResearchJobSummary]:
    return [
        ResearchJobSummary(id=job.id, query=job.query, status=job.status, created_at=job.created_at)
        for job in store.list()
        if can_see(job, caller)
    ]


@router.get("/{job_id}", response_model=ResearchJob)
def get_research_job(
    job_id: str,
    store: JobStore = Depends(get_job_store),
    caller: str | None = Depends(require_api_key),
) -> ResearchJob:
    # Another user's job gets the same 404 as an unknown id, so ids are not revealed.
    job = store.get(job_id)
    if job is None or not can_see(job, caller):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found")
    return job


@router.get("/{job_id}/briefing.wav", responses={200: {"content": {"audio/wav": {}}}})
async def get_briefing(
    job_id: str,
    store: JobStore = Depends(get_job_store),
    speech: GroqSpeech | None = Depends(get_speech),
    cache: TTLCache[str, bytes] = Depends(get_briefing_cache),
    caller: str | None = Depends(require_api_key),
) -> Response:
    """The finished report read aloud, as a WAV file. Generated on first request, then cached."""
    job = store.get(job_id)
    if job is None or not can_see(job, caller):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found")
    if job.status != JobStatus.COMPLETED or not job.report:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The audio briefing is available once the report is ready",
        )
    if speech is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Audio briefings need GROQ_API_KEY to be set",
        )

    audio = cache.get(job.id)
    if audio is None:
        try:
            audio = await speech.briefing(job.report, get_settings().briefing_max_chars)
        except SpeechError as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
        cache.set(job.id, audio)
    return Response(content=audio, media_type="audio/wav")
