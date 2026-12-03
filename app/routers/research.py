"""Research job endpoints.

POST starts a job in the background and returns immediately. Clients poll
GET /api/research/{id} until the status is `completed` or `failed`.
"""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status

from app.agent.runner import ResearchRunner
from app.dependencies import get_job_store, get_research_runner
from app.schemas import ResearchJob, ResearchJobSummary, ResearchRequest
from app.store import JobStore

router = APIRouter(prefix="/api/research", tags=["research"])


@router.post("", response_model=ResearchJob, status_code=status.HTTP_202_ACCEPTED)
async def create_research_job(
    request: ResearchRequest,
    background_tasks: BackgroundTasks,
    store: JobStore = Depends(get_job_store),
    runner: ResearchRunner = Depends(get_research_runner),
) -> ResearchJob:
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
