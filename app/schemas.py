"""Request and response models for the research API."""

from datetime import datetime
from enum import Enum
from typing import Literal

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
    # Who published the source, when known. Set for YouTube sources to the channel name.
    publisher: str | None = None
    # Cleaned page text. Internal only: kept out of API responses.
    content: str = Field(default="", exclude=True)

    @property
    def text(self) -> str:
        """The best text available for this source: page content, else the snippet."""
        return self.content or self.snippet


class Claim(BaseModel):
    """One factual claim from the report, with how well the sources support it."""

    text: str
    # 0 means no source supports the claim, 1 means a source states it directly.
    confidence: float = Field(..., ge=0, le=1)
    # 1-based numbers of the sources that support the claim, matching the report's citations.
    sources: list[int] = []


class MediaItem(BaseModel):
    """An image or video result returned with a job. It is shown in the output and never sent to a model."""

    kind: Literal["image", "video"]
    title: str = ""
    # The page the image or video is on
    url: str
    thumbnail_url: str | None = None
    engine: str = ""


class ResearchJob(BaseModel):
    id: str
    query: str
    status: JobStatus
    created_at: datetime
    updated_at: datetime
    # Name of the user who created the job. Internal only: kept out of API responses.
    owner: str | None = Field(default=None, exclude=True)
    rounds: int = 0
    search_queries: list[str] = []
    sources: list[Source] = []
    report: str | None = None
    # True when the final report agrees with its sources, False when issues remain
    # after the revision cap, None when verification did not run.
    verified: bool | None = None
    verification_issues: list[str] = []
    # Claim map for the report. Empty when it was not built for this job.
    claims: list[Claim] = []
    # Image and video results for the question. Not used by any model.
    media: list[MediaItem] = []
    error: str | None = None


class ResearchJobSummary(BaseModel):
    id: str
    query: str
    status: JobStatus
    created_at: datetime


class HealthResponse(BaseModel):
    status: str = "ok"
