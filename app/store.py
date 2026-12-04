"""In-memory store for research jobs.

Jobs live in process memory, so they are lost on restart. The store is
behind a small interface so it can be swapped for a database later.
"""

from datetime import datetime, timezone
from uuid import uuid4

from app.schemas import JobStatus, ResearchJob


def _now() -> datetime:
    return datetime.now(timezone.utc)


class JobStore:
    def __init__(self) -> None:
        self._jobs: dict[str, ResearchJob] = {}

    def create(self, query: str) -> ResearchJob:
        now = _now()
        job = ResearchJob(
            id=uuid4().hex,
            query=query,
            status=JobStatus.PENDING,
            created_at=now,
            updated_at=now,
        )
        self._jobs[job.id] = job
        return job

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


_store = JobStore()


def get_store() -> JobStore:
    return _store
