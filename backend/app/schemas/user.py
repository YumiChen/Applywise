import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    created_at: datetime


class UserSettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    # AI-written cover letters wait for the user's approval before the browser agent uses them.
    review_cover_letters: bool
    # The browser agent ticks terms / privacy policy consents needed to apply.
    accept_application_consents: bool
    # The browser agent fills in cover letter fields (a letter is written when a form has one).
    fill_cover_letters: bool
    # The browser agent submits a completely filled-in application (off by default).
    auto_submit_applications: bool


class UserSettingsIn(BaseModel):
    review_cover_letters: bool | None = None
    accept_application_consents: bool | None = None
    fill_cover_letters: bool | None = None
    auto_submit_applications: bool | None = None
