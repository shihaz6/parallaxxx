"""In-memory store for research jobs.

Jobs live in process memory, so they are lost on restart. The store is
behind a small interface so it can be swapped for a database later.
"""

from datetime import datetime, timezone
from uuid import uuid4

from app.config import get_settings
from app.schemas import JobStatus, ResearchJob

FINISHED = (JobStatus.COMPLETED, JobStatus.FAILED)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class JobStore:
    """Keeps at most `max_jobs` jobs. When full, the oldest finished jobs are dropped.

    Queued and running jobs are never dropped, so the store can briefly exceed the limit
    while many jobs are active.
    """

    def __init__(self, max_jobs: int = 500) -> None:
        self._jobs: dict[str, ResearchJob] = {}
        self._max_jobs = max_jobs

    def create(self, query: str, owner: str | None = None) -> ResearchJob:
        now = _now()
        job = ResearchJob(
            id=uuid4().hex,
            query=query,
            status=JobStatus.PENDING,
            created_at=now,
            updated_at=now,
            owner=owner,
        )
        self._jobs[job.id] = job
        self._drop_oldest_finished()
        return job

    def _drop_oldest_finished(self) -> None:
        excess = len(self._jobs) - self._max_jobs
        if excess <= 0:
            return
        finished = sorted(
            (job for job in self._jobs.values() if job.status in FINISHED),
            key=lambda job: job.created_at,
        )
        for job in finished[:excess]:
            del self._jobs[job.id]

    def get(self, job_id: str) -> ResearchJob | None:
        return self._jobs.get(job_id)

    def count_active(self) -> int:
        """Jobs that are queued or running. Counts without copying or sorting the jobs."""
        return sum(1 for job in self._jobs.values() if job.status in (JobStatus.PENDING, JobStatus.RUNNING))

    def list(self) -> list[ResearchJob]:
        return sorted(self._jobs.values(), key=lambda job: job.created_at, reverse=True)

    def update(self, job_id: str, **changes) -> ResearchJob:
        job = self._jobs[job_id]
        updated = job.model_copy(update={**changes, "updated_at": _now()})
        self._jobs[job_id] = updated
        return updated


_store: JobStore | None = None


def get_store() -> JobStore:
    global _store
    if _store is None:
        _store = JobStore(max_jobs=get_settings().max_stored_jobs)
    return _store
