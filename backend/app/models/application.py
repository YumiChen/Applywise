"""Applications: one per (user, selected job) attempt, with an explicit status state machine.

Every status change and approval is appended to ``job_events`` (the application's history,
and later the source for live updates). Approval gates are timestamped on the record:
job selection -> tailored-resume approval -> application review (M7) -> final submission (M7).

Filling in the employer's form (M5) happens in a cloud browser session (``browser_sessions``):
``filling`` while it is open, ``form_filled`` once the form is complete in that browser. When
the browser closes, the filled form is gone with it and the application returns to ``ready``.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.mixins import Timestamps, UUIDPrimaryKey


class ApplicationStatus(StrEnum):
    TAILORING_QUEUED = "tailoring_queued"  # waiting for a worker
    TAILORING = "tailoring"  # worker is writing the tailored resume
    TAILORING_FAILED = "tailoring_failed"  # retry, or tailor manually
    RESUME_REVIEW = "resume_review"  # tailored draft waiting for the user's approval
    READY = "ready"  # tailored resume approved; next: filling in the application
    FILLING = "filling"  # a browser session is filling in the employer's form
    FORM_FILLED = "form_filled"  # the form is complete in the open browser; next: review (M7)
    # The AI submitted it (only for users who turned on automatic submission). Terminal.
    SUBMITTED = "submitted"
    CANCELLED = "cancelled"  # terminal; history is kept


# Allowed transitions. Anything else is a bug or a stale client and is refused.
TRANSITIONS: dict[ApplicationStatus, frozenset[ApplicationStatus]] = {
    ApplicationStatus.TAILORING_QUEUED: frozenset(
        {ApplicationStatus.TAILORING, ApplicationStatus.CANCELLED}
    ),
    ApplicationStatus.TAILORING: frozenset(
        {
            ApplicationStatus.RESUME_REVIEW,
            ApplicationStatus.TAILORING_FAILED,
            ApplicationStatus.TAILORING_QUEUED,  # lost worker: requeued by the scheduler
            ApplicationStatus.CANCELLED,
        }
    ),
    ApplicationStatus.TAILORING_FAILED: frozenset(
        {
            ApplicationStatus.TAILORING_QUEUED,
            ApplicationStatus.RESUME_REVIEW,  # "tailor it myself"
            ApplicationStatus.SUBMITTED,  # the user applied themselves
            ApplicationStatus.CANCELLED,
        }
    ),
    ApplicationStatus.RESUME_REVIEW: frozenset(
        {
            ApplicationStatus.READY,
            ApplicationStatus.TAILORING_QUEUED,  # regenerate
            ApplicationStatus.SUBMITTED,  # the user applied themselves
            ApplicationStatus.CANCELLED,
        }
    ),
    ApplicationStatus.READY: frozenset(
        {
            ApplicationStatus.RESUME_REVIEW,  # edit the approved resume as a new version
            ApplicationStatus.FILLING,
            ApplicationStatus.SUBMITTED,  # the user applied themselves
            ApplicationStatus.CANCELLED,
        }
    ),
    ApplicationStatus.FILLING: frozenset(
        {
            ApplicationStatus.FORM_FILLED,
            ApplicationStatus.SUBMITTED,
            ApplicationStatus.READY,  # the browser closed (stopped, failed or expired)
            ApplicationStatus.CANCELLED,
        }
    ),
    ApplicationStatus.FORM_FILLED: frozenset(
        {
            ApplicationStatus.FILLING,  # the AI is asked to continue
            ApplicationStatus.SUBMITTED,
            ApplicationStatus.READY,
            ApplicationStatus.CANCELLED,
        }
    ),
    ApplicationStatus.SUBMITTED: frozenset(),
    ApplicationStatus.CANCELLED: frozenset(),
}
# Not cancelled (one per user and job). Includes submitted ones.
ACTIVE_STATUSES = tuple(s for s in ApplicationStatus if s != ApplicationStatus.CANCELLED)
# Still in progress: can be cancelled (a submitted application can't be taken back).
IN_PROGRESS_STATUSES = tuple(s for s in ACTIVE_STATUSES if s != ApplicationStatus.SUBMITTED)


def can_transition(current: str, new: str) -> bool:
    return ApplicationStatus(new) in TRANSITIONS[ApplicationStatus(current)]


class Application(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "applications"
    __table_args__ = (
        # One in-progress application per user and job; cancelled ones stay as history.
        Index(
            "uq_applications_one_active_per_job",
            "user_id",
            "job_id",
            unique=True,
            postgresql_where=text("status <> 'cancelled'"),
        ),
        Index("ix_applications_user_updated", "user_id", "updated_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    # The approved master resume tailoring starts from (fixed for this application).
    master_resume_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("resumes.id", ondelete="SET NULL")
    )
    # Current tailored version (draft while in resume_review, approved once ready).
    tailored_resume_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("resumes.id", ondelete="SET NULL")
    )
    tailoring_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # User-safe message for the last failure.
    error: Mapped[str | None] = mapped_column(String(500))

    # Approval gates.
    selected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resume_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Who submitted it: "ai" (automatic submission) or "user" (marked submitted by the user).
    submitted_by: Mapped[str | None] = mapped_column(String(16))

    # Cover letter, written when the employer's form asks for one (M5).
    # None | generating | review (waiting for the user) | approved | failed
    cover_letter_status: Mapped[str | None] = mapped_column(String(16))
    cover_letter: Mapped[str | None] = mapped_column(Text)
    cover_letter_error: Mapped[str | None] = mapped_column(String(500))
    cover_letter_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # user_cancelled | job_unselected | career_profile_changed | job_closed | applied_elsewhere
    cancel_reason: Mapped[str | None] = mapped_column(String(64))


class JobEvent(Base):
    """Append-only application history. Never holds secrets or resume content."""

    __tablename__ = "job_events"
    __table_args__ = (Index("ix_job_events_application_id", "application_id", "id"),)

    # Monotonic id: clients resume from the last id they saw.
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor: Mapped[str] = mapped_column(String(16), nullable=False)  # user | system | ai
    from_status: Mapped[str | None] = mapped_column(String(32))
    to_status: Mapped[str | None] = mapped_column(String(32))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
