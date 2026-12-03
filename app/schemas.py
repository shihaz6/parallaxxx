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
    error: str | None = None


class ResearchJobSummary(BaseModel):
    id: str
    query: str
    status: JobStatus
    created_at: datetime


class HealthResponse(BaseModel):
    status: str = "ok"
