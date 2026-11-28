import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.resume import ResumeOut


class ApplicationBrief(BaseModel):
    """What job cards show about an in-progress application."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: str


class ApplicationJob(BaseModel):
    id: uuid.UUID
    title: str
    company: str | None
    location: str | None
    job_url: str | None
    description: str | None = None


class ApplicationSummaryOut(BaseModel):
    id: uuid.UUID
    status: str
    job: ApplicationJob
    error: str | None
    selected_at: datetime
    resume_approved_at: datetime | None
    submitted_at: datetime | None = None
    submitted_by: str | None = None  # ai | user
    cancelled_at: datetime | None
    cancel_reason: str | None
    created_at: datetime
    updated_at: datetime
    # What the user must do next, or None while nothing waits on them (services/attention.py):
    # review_resume | tailoring_failed | review_cover_letter | fix_cover_letter | sign_in |
    # agent_needs_you | agent_stopped | review_form
    action_required: str | None = None


class AttentionOut(BaseModel):
    """An application waiting for the user."""

    application_id: uuid.UUID
    action: str
    job_title: str
    company: str | None
    since: datetime


class UnansweredQuestionOut(BaseModel):
    label: str
    field_type: str | None = None
    required: bool = False
    options: list[str] = Field(default_factory=list)


class BrowserFileOut(BaseModel):
    kind: str  # resume | cover_letter
    name: str  # as the employer's form sees it


class BrowserSessionOut(BaseModel):
    """A cloud browser filling in the form. Never includes the Live View URL."""

    id: uuid.UUID
    status: str  # active | ended
    control: str  # resuming | ai | waiting | user
    outcome: str | None  # form_filled | needs_sign_in | needs_user | blocked | no_form
    message: str | None
    # The employer's confirmation, when the AI submitted the application.
    confirmation: str | None = None
    filled_fields: list[str]
    unanswered_questions: list[UnansweredQuestionOut]
    error: str | None
    run_count: int
    # Total so far = agent (model) + browser time + proxy traffic, in USD.
    cost_usd: float
    agent_cost_usd: float
    browser_cost_usd: float
    proxy_cost_usd: float
    live_view_available: bool
    # Files given to the agent to upload (the tailored resume PDF, the cover letter PDF).
    files: list[BrowserFileOut] = Field(default_factory=list)
    live_until: datetime | None
    created_at: datetime
    ended_at: datetime | None
    end_reason: str | None


class CoverLetterOut(BaseModel):
    # generating | review | approved | failed
    status: str
    text: str | None
    error: str | None
    approved_at: datetime | None


class ApplicationOut(ApplicationSummaryOut):
    master_resume_id: uuid.UUID | None
    tailored_resume: ResumeOut | None
    # Master content, for the "compare with your resume" view.
    master_content: dict[str, Any] | None
    master_label: str | None
    ai_tailoring_enabled: bool
    # True when the tailored draft has flagged items that need explicit confirmation.
    approval_needs_acknowledgment: bool
    browser_automation_enabled: bool
    # The current (or most recent) browser session.
    browser: BrowserSessionOut | None
    # Written when the employer's form requires one.
    cover_letter: CoverLetterOut | None
    ai_cover_letters_enabled: bool
    # The user's setting: AI-written cover letters wait for their approval.
    review_cover_letters: bool
    # The user's settings for what the browser agent may do.
    fill_cover_letters: bool
    auto_submit_applications: bool


class JobEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_type: str
    actor: str
    from_status: str | None
    to_status: str | None
    data: dict[str, Any]
    created_at: datetime


class TailorIn(BaseModel):
    mode: Literal["ai", "manual"] = "ai"


class ApproveResumeIn(BaseModel):
    acknowledge_warnings: bool = False


class StartApplicationIn(BaseModel):
    job_id: uuid.UUID


class HandBackIn(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class CoverLetterIn(BaseModel):
    text: str = Field(min_length=1, max_length=8000)


class LiveViewOut(BaseModel):
    url: str
    interactive: bool
    live_until: datetime | None
