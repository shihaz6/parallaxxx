"""Request and response models for the research API."""

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field


class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class ResearchRequest(BaseModel):
    query: str = Field(..., min_length=3, max_length=500, description="The research question")


class Source(BaseModel):
    title: str
    url: str
    snippet: str = ""
    # Cleaned page text. Internal only: kept out of API responses.
    content: str = Field(default="", exclude=True)

    @property
    def text(self) -> str:
        """The best text available for this source: page content, else the snippet."""
        return self.content or self.snippet


class ResearchJob(BaseModel):
    id: str
    query: str
    status: JobStatus
    created_at: datetime
    updated_at: datetime
    rounds: int = 0
    search_queries: list[str] = []
    sources: list[Source] = []
    report: str | None = None
    # True when the final report agrees with its sources, False when issues remain
    # after the revision cap, None when verification did not run.
    verified: bool | None = None
    verification_issues: list[str] = []
    error: str | None = None


class ResearchJobSummary(BaseModel):
    id: str
    query: str
    status: JobStatus
    created_at: datetime


class HealthResponse(BaseModel):
    status: str = "ok"
