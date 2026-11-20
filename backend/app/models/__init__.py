"""Import every model so Alembic autogenerate and relationship resolution see them."""

from app.models.application import Application, JobEvent
from app.models.application_answer import ApplicationAnswer
from app.models.audit import AuditEvent
from app.models.auth import MagicLinkToken, UserSession
from app.models.browser_session import BrowserSession
from app.models.job import IngestionRun, Job, JobEmbedding, JobLink, JobMatch, JobReview
from app.models.job_preference import JobPreference
from app.models.llm_run import LLMRun
from app.models.profile import UserProfile
from app.models.resume import Resume
from app.models.user import User

__all__ = [
    "Application",
    "ApplicationAnswer",
    "AuditEvent",
    "BrowserSession",
    "IngestionRun",
    "Job",
    "JobEmbedding",
    "JobEvent",
    "JobLink",
    "JobMatch",
    "JobPreference",
    "JobReview",
    "LLMRun",
    "MagicLinkToken",
    "Resume",
    "User",
    "UserProfile",
    "UserSession",
]
