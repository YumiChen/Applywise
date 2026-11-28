import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.models.job import JobLinkMode, ReviewDecision
from app.schemas.application import ApplicationBrief
from app.schemas.job_preference import MatchingStatus


class DimensionScore(BaseModel):
    score: int | None
    weight: float
    label: str
    detail: str
    must_have_failed: bool = False


class MatchOut(BaseModel):
    overall_score: int
    recommendation: str
    dimension_scores: dict[str, DimensionScore]
    strengths: list[str]
    gaps: list[str]
    mismatches: list[str]
    explanation: str
    # Decision model that contributed the "ai_fit" dimension, if any.
    scoring_model: str | None
    first_matched_at: datetime


class JobSummaryOut(BaseModel):
    id: uuid.UUID
    title: str
    company: str | None
    location: str | None
    country: str | None
    work_mode: str | None
    employment_type: str | None
    seniority: str | None
    salary_min: int | None
    salary_max: int | None
    currency: str | None
    salary_period: str | None
    posted_at: datetime | None
    availability_status: str
    # Only a URL that exists in the source; null otherwise.
    job_url: str | None
    excerpt: str | None
    has_description: bool
    source: str
    # The user added this job by pasting its link.
    from_link: bool = False
    review_decision: ReviewDecision | None
    # Marked "already applied": the user applied outside ApplyWise.
    applied_elsewhere: bool = False
    # The in-progress application for this job, if any.
    application: ApplicationBrief | None = None
    match: MatchOut


class JobDetailOut(JobSummaryOut):
    description: str | None
    source_metadata: dict[str, Any]
    last_imported_at: datetime
    review_notes: str | None


class JobPage(BaseModel):
    items: list[JobSummaryOut]
    total: int
    limit: int
    offset: int


class ReviewIn(BaseModel):
    decision: ReviewDecision
    notes: str | None = Field(default=None, max_length=2000)


class DiscoverySummary(BaseModel):
    matching_status: MatchingStatus
    matching_error: str | None
    minimum_match_score: int
    counts: dict[str, int]
    hidden_below_threshold: int
    last_discovery_at: datetime | None
    next_discovery_at: datetime | None
    catalog_last_imported_at: datetime | None
    top_matches: list[JobSummaryOut]


class JobLinksIn(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=50)
    mode: JobLinkMode = JobLinkMode.REVIEW


class JobLinkOut(BaseModel):
    id: uuid.UUID
    url: str
    mode: JobLinkMode
    status: str  # reading | added | closed | failed
    # catalog | ats_api | structured_data | ai | manual
    method: str | None
    error: str | None
    job_id: uuid.UUID | None
    job_title: str | None
    created_at: datetime
    updated_at: datetime


class JobLinkDetailsIn(BaseModel):
    title: str = Field(min_length=2, max_length=500)
    company: str | None = Field(default=None, max_length=300)
    location: str | None = Field(default=None, max_length=500)
    description: str = Field(min_length=50, max_length=50_000)


class JobManualIn(JobLinkDetailsIn):
    """A job the user describes themselves, with the link to apply at."""

    url: str = Field(min_length=1, max_length=2048)
    mode: JobLinkMode = JobLinkMode.REVIEW
