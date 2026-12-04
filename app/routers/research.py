"""Research job endpoints.

POST starts a job in the background and returns immediately. Clients poll
GET /api/research/{id} until the status is `completed` or `failed`.

POST is rate limited per client address, and the number of jobs queued or
running at once is capped. Both limits answer with 429.
"""

import math

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status

from app.agent.runner import ResearchRunner
from app.dependencies import (
    get_concurrency_limit,
    get_job_store,
    get_rate_limiter,
    get_research_runner,
)
from app.ratelimit import SlidingWindowLimiter
from app.schemas import JobStatus, ResearchJob, ResearchJobSummary, ResearchRequest
from app.store import JobStore

router = APIRouter(prefix="/api/research", tags=["research"])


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
) -> ResearchJob:
    active = sum(1 for job in store.list() if job.status in (JobStatus.PENDING, JobStatus.RUNNING))
    if concurrency_limit and active >= concurrency_limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many research jobs are running. Try again when one finishes.",
        )
    job = store.create(request.query.strip())
    background_tasks.add_task(runner.run, job.id)
    return job


@router.get("", response_model=list[ResearchJobSummary])
def list_research_jobs(store: JobStore = Depends(get_job_store)) -> list[ResearchJobSummary]:
    return [
        ResearchJobSummary(id=job.id, query=job.query, status=job.status, created_at=job.created_at)
        for job in store.list()
    ]


@router.get("/{job_id}", response_model=ResearchJob)
def get_research_job(job_id: str, store: JobStore = Depends(get_job_store)) -> ResearchJob:
    job = store.get(job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found")
    return job
