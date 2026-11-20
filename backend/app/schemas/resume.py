import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.structured_resume import StructuredResume


class ResumeSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    label: str
    version: int
    resume_kind: str
    source: str
    approval_status: str
    is_active: bool
    filename: str | None
    mime_type: str | None
    size_bytes: int | None
    extraction_status: str
    source_resume_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    approved_at: datetime | None


class ResumeOut(ResumeSummaryOut):
    structured_content: StructuredResume | None
    extraction_error: str | None
    extraction_warnings: list[dict[str, Any]]
    generated_by: str | None
    has_original_file: bool
    extracted_text: str | None


class ManualResumeCreate(BaseModel):
    label: str = Field(default="My resume", min_length=1, max_length=200)
    structured_content: StructuredResume = Field(default_factory=StructuredResume)


class ResumeUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=200)
    structured_content: StructuredResume | None = None


class SetActiveRequest(BaseModel):
    # The client must show the "this affects your workflow" confirmation before sending true.
    confirm_workflow_reset: bool = False
