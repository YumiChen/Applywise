import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.mixins import Timestamps, UUIDPrimaryKey


class ResumeKind(StrEnum):
    MASTER = "master"
    JOB_TAILORED = "job_tailored"


class ApprovalStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    SUPERSEDED = "superseded"


class ResumeSource(StrEnum):
    UPLOAD = "upload"
    MANUAL = "manual"
    NEW_VERSION = "new_version"
    TAILORED = "tailored"


class ExtractionStatus(StrEnum):
    NOT_APPLICABLE = "not_applicable"  # manual entry / copied version
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class Resume(UUIDPrimaryKey, Timestamps, Base):
    """A resume version.

    Drafts are editable. Approved versions are immutable — editing one creates a new draft
    version. Only approved master resumes can be active, and only the active resume is used
    for matching.
    """

    __tablename__ = "resumes"
    __table_args__ = (
        UniqueConstraint("user_id", "version", name="uq_resumes_user_version"),
        # At most one active resume per user.
        Index(
            "uq_resumes_one_active_per_user",
            "user_id",
            unique=True,
            postgresql_where=text("is_active"),
        ),
        Index("ix_resumes_user_created", "user_id", "created_at"),
        CheckConstraint(
            "NOT is_active OR (approval_status = 'approved' AND resume_kind = 'master')",
            name="active_requires_approved_master",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    resume_kind: Mapped[str] = mapped_column(String(16), nullable=False, default=ResumeKind.MASTER)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    approval_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=ApprovalStatus.DRAFT
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # Version this one was derived from (new version of a master, or the master a tailored
    # resume was generated from).
    source_resume_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("resumes.id", ondelete="SET NULL")
    )

    # Original upload (preserved unchanged).
    filename: Mapped[str | None] = mapped_column(String(255))
    storage_path: Mapped[str | None] = mapped_column(String(512))
    mime_type: Mapped[str | None] = mapped_column(String(128))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(String(64))

    extracted_text: Mapped[str | None] = mapped_column(Text)
    structured_content: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    extraction_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=ExtractionStatus.NOT_APPLICABLE
    )
    extraction_error: Mapped[str | None] = mapped_column(String(500))
    # Items in the structured content that could not be found in the source text.
    extraction_warnings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    extraction_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # e.g. "llm:openai:gpt-4.1-mini/resume_extraction@v1" or "user"
    generated_by: Mapped[str | None] = mapped_column(String(255))

    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
