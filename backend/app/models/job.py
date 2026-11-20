"""Shared job catalog, per-user match results and review decisions."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    REAL,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.mixins import Timestamps, UUIDPrimaryKey


class AvailabilityStatus(StrEnum):
    # The dataset doesn't say whether a listing is still open, so imports start as "unknown"
    # and are never assumed "open".
    UNKNOWN = "unknown"
    OPEN = "open"
    EXPIRED = "expired"
    UNAVAILABLE = "unavailable"
    STALE = "stale"


class WorkMode(StrEnum):
    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"


class EmploymentType(StrEnum):
    FULL_TIME = "full_time"
    PART_TIME = "part_time"
    CONTRACT = "contract"
    TEMPORARY = "temporary"
    INTERNSHIP = "internship"


class Seniority(StrEnum):
    INTERN = "intern"
    JUNIOR = "junior"
    MID = "mid"
    SENIOR = "senior"
    LEAD = "lead"
    PRINCIPAL = "principal"
    MANAGER = "manager"
    DIRECTOR = "director"
    EXECUTIVE = "executive"


class Recommendation(StrEnum):
    EXCELLENT = "excellent_match"
    STRONG = "strong_match"
    POTENTIAL = "potential_match"
    WEAK = "weak_match"
    NOT_RECOMMENDED = "not_recommended"


class ReviewDecision(StrEnum):
    SHORTLISTED = "shortlisted"
    REJECTED = "rejected"
    SELECTED = "selected"
    APPROVED_FOR_PREPARATION = "approved_for_preparation"
    # The user already applied for this job outside ApplyWise.
    APPLIED = "applied"


class Job(UUIDPrimaryKey, Timestamps, Base):
    """A normalized listing in the shared catalog (imported once, matched for every user).

    Fields the source doesn't provide (salary, work mode, employment type, seniority…) are
    derived conservatively from the listing text and left NULL when not stated.
    """

    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("source", "source_job_id", name="uq_jobs_source_record"),
        Index("ix_jobs_first_imported_at", "first_imported_at"),
        Index("ix_jobs_posted_at", "posted_at"),
        Index("ix_jobs_dedupe_key", "dedupe_key"),
        CheckConstraint(
            "availability_status IN ('unknown','open','expired','unavailable','stale')",
            name="availability_status_valid",
        ),
    )

    source: Mapped[str] = mapped_column(String(64), nullable=False)
    # Stable record id within the source (feder-cr/jobs has none: sha256 of the normalized
    # posting URL — see services/job_sources/huggingface.py).
    source_job_id: Mapped[str] = mapped_column(String(128), nullable=False)
    # Provenance: dataset build, file, original URL, raw fields that were normalized away.
    source_metadata: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    first_imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # When the source last published this record (dataset build time).
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    availability_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=AvailabilityStatus.UNKNOWN
    )

    title: Mapped[str] = mapped_column(String(500), nullable=False)
    company: Mapped[str | None] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text)
    description_hash: Mapped[str | None] = mapped_column(String(64))
    location: Mapped[str | None] = mapped_column(String(500))
    country: Mapped[str | None] = mapped_column(String(2))  # ISO 3166-1 alpha-2, as given

    # Derived from the listing text; NULL = not stated.
    salary_min: Mapped[int | None] = mapped_column(Integer)
    salary_max: Mapped[int | None] = mapped_column(Integer)
    currency: Mapped[str | None] = mapped_column(String(3))
    salary_period: Mapped[str | None] = mapped_column(String(8))  # year | month | hour
    employment_type: Mapped[str | None] = mapped_column(String(16))
    work_mode: Mapped[str | None] = mapped_column(String(8))
    seniority: Mapped[str | None] = mapped_column(String(16))
    min_years_experience: Mapped[int | None] = mapped_column(Integer)
    education_level: Mapped[str | None] = mapped_column(String(16))

    # Only a URL actually present in the source; never constructed.
    job_url: Mapped[str | None] = mapped_column(String(2048))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Same company + title + location across sources/URLs -> shown once per user.
    dedupe_key: Mapped[str] = mapped_column(String(64), nullable=False)


class JobMatch(UUIDPrimaryKey, Timestamps, Base):
    """A user's score for a job. Below-threshold rows are kept (audit) but never returned."""

    __tablename__ = "job_matches"
    __table_args__ = (
        UniqueConstraint("user_id", "job_id", name="uq_job_matches_user_job"),
        Index("ix_job_matches_user_cycle_score", "user_id", "match_cycle", "overall_score"),
        CheckConstraint("overall_score BETWEEN 0 AND 100", name="overall_score_range"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    # Matching cycle this score belongs to; results from earlier cycles are invalid.
    match_cycle: Mapped[int] = mapped_column(Integer, nullable=False)
    overall_score: Mapped[int] = mapped_column(Integer, nullable=False)
    # {dimension: {"score": int|None, "weight": float, "detail": str}}; "ai_fit" once the
    # decision model has scored it.
    dimension_scores: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    strengths: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    # Qualifications the listing asks for that the resume doesn't show.
    gaps: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    # Conflicts with the user's preferences.
    mismatches: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    recommendation: Mapped[str] = mapped_column(String(24), nullable=False)
    # Deterministic one-paragraph summary (always present).
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    # Decision model ("provider:model/prompt_version") that added the ai_fit dimension, if any.
    scoring_model: Mapped[str | None] = mapped_column(String(255))
    # Excluded company: never shown regardless of threshold.
    excluded: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    mandatory_failed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    scoring_version: Mapped[str] = mapped_column(String(32), nullable=False)
    first_matched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class JobReview(UUIDPrimaryKey, Base):
    """A user's decision on a job. Selecting is the job-level approval that unlocks tailoring."""

    __tablename__ = "job_reviews"
    __table_args__ = (
        UniqueConstraint("user_id", "job_id", name="uq_job_reviews_user_job"),
        CheckConstraint(
            "decision IN ('shortlisted','rejected','selected','approved_for_preparation',"
            "'applied')",
            name="decision_valid",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    # Listing version the decision was made on (a changed listing can resurface a rejection).
    description_hash: Mapped[str | None] = mapped_column(String(64))
    notes: Mapped[str | None] = mapped_column(String(2000))
    # Marked "already applied" from Discover Jobs: the user applied outside ApplyWise.
    applied_elsewhere: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    reviewed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class JobEmbedding(Base):
    """Cached job-text embeddings per embedding model (shared across users)."""

    __tablename__ = "job_embeddings"

    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True
    )
    model: Mapped[str] = mapped_column(String(255), primary_key=True)
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    vector: Mapped[list[float]] = mapped_column(ARRAY(REAL), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class IngestionRun(UUIDPrimaryKey, Base):
    """One catalog import (scheduled, or a backfill for a user's new preferences)."""

    __tablename__ = "ingestion_runs"
    __table_args__ = (Index("ix_ingestion_runs_source_started", "source", "started_at"),)

    source: Mapped[str] = mapped_column(String(64), nullable=False)
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)  # scheduled | backfill
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    build: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # running|succeeded|failed
    # Newest source timestamp covered; the next scheduled run starts from here.
    watermark: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    chunks_read: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_scanned: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_kept: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    inserted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(String(500))
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class JobLinkStatus(StrEnum):
    READING = "reading"
    ADDED = "added"
    # The posting says (or its page shows) it no longer takes applications.
    CLOSED = "closed"
    # Couldn't read it: the user can enter the details themselves.
    FAILED = "failed"


class JobLinkMode(StrEnum):
    REVIEW = "review"  # score it and put it in To review
    SHORTLIST = "shortlist"  # put it straight into Shortlisted


class JobLink(UUIDPrimaryKey, Timestamps, Base):
    """A posting link a user pasted. Its job stays visible to that user whatever its score
    (they asked for it), and is re-scored with every matching cycle."""

    __tablename__ = "job_links"
    __table_args__ = (
        UniqueConstraint("user_id", "url_key", name="uq_job_links_user_url"),
        Index("ix_job_links_user_created", "user_id", "created_at"),
        Index("ix_job_links_job_id", "job_id"),
        CheckConstraint("status IN ('reading','added','closed','failed')", name="status_valid"),
        CheckConstraint("mode IN ('review','shortlist')", name="mode_valid"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    # sha256 of the normalized URL: the same id the dataset uses, so a pasted link that's
    # already in the catalog reuses that job.
    url_key: Mapped[str] = mapped_column(String(64), nullable=False)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    # How the details were read: catalog | ats_api | structured_data | ai | manual.
    method: Mapped[str | None] = mapped_column(String(32))
    error: Mapped[str | None] = mapped_column(String(500))
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
