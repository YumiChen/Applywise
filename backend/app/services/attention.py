"""Which applications are waiting for the user, and why.

An application needs the user when its workflow can't go on without them: a tailored resume or
cover letter to review, a failed step to retry, or a browser the AI has stopped in (a sign-in, a
question it can't answer, a filled-in form to check and submit). Shown on the applications list,
the dashboard, and as in-site notifications.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Application, BrowserSession, Job
from app.models.application import ApplicationStatus as S
from app.models.browser_session import BrowserControl as C
from app.models.browser_session import BrowserSessionStatus
from app.services.cover_letter_service import FAILED as CL_FAILED
from app.services.cover_letter_service import REVIEW as CL_REVIEW


class Action(StrEnum):
    REVIEW_RESUME = "review_resume"
    TAILORING_FAILED = "tailoring_failed"
    REVIEW_COVER_LETTER = "review_cover_letter"
    FIX_COVER_LETTER = "fix_cover_letter"
    SIGN_IN = "sign_in"
    AGENT_NEEDS_YOU = "agent_needs_you"
    AGENT_STOPPED = "agent_stopped"
    REVIEW_FORM = "review_form"


_TERMINAL = (S.SUBMITTED, S.CANCELLED)


def action_required(app: Application, session: BrowserSession | None) -> Action | None:
    """What the user must do next for this application, or None while nothing waits on them.

    ``session``: the application's open browser session, if any."""
    if app.status in _TERMINAL:
        return None
    if app.status == S.RESUME_REVIEW:
        return Action.REVIEW_RESUME
    if app.status == S.TAILORING_FAILED:
        return Action.TAILORING_FAILED
    if app.status in (S.FILLING, S.FORM_FILLED):
        if app.cover_letter_status == CL_REVIEW:
            return Action.REVIEW_COVER_LETTER
        if app.cover_letter_status == CL_FAILED:
            return Action.FIX_COVER_LETTER
    open_session = session if session and session.status == BrowserSessionStatus.ACTIVE else None
    if open_session is not None and open_session.control == C.WAITING:
        if open_session.error:
            return Action.AGENT_STOPPED
        if open_session.outcome == "needs_sign_in":
            return Action.SIGN_IN
        if open_session.outcome == "needs_cover_letter":
            return None  # the cover letter is being written; the AI carries on with it
        if open_session.outcome != "form_filled" and app.status == S.FILLING:
            return Action.AGENT_NEEDS_YOU
    if app.status == S.FORM_FILLED and (open_session is None or open_session.control != C.USER):
        return Action.REVIEW_FORM
    return None


async def open_sessions(
    db: AsyncSession, user_id: uuid.UUID, app_ids: list[uuid.UUID] | None = None
) -> dict[uuid.UUID, BrowserSession]:
    """The open browser session of each of the user's applications (at most one each)."""
    query = select(BrowserSession).where(
        BrowserSession.user_id == user_id,
        BrowserSession.status == BrowserSessionStatus.ACTIVE,
    )
    if app_ids is not None:
        if not app_ids:
            return {}
        query = query.where(BrowserSession.application_id.in_(app_ids))
    return {s.application_id: s for s in (await db.execute(query)).scalars()}


@dataclass(frozen=True)
class Attention:
    application_id: uuid.UUID
    action: Action
    job_title: str
    company: str | None
    since: datetime


async def for_user(db: AsyncSession, user_id: uuid.UUID) -> list[Attention]:
    """The user's applications waiting for them, longest-waiting first."""
    rows = (
        await db.execute(
            select(Application, Job)
            .join(Job, Job.id == Application.job_id)
            .where(Application.user_id == user_id, Application.status.not_in(_TERMINAL))
        )
    ).all()
    sessions = await open_sessions(db, user_id)
    out = []
    for app, job in rows:
        session = sessions.get(app.id)
        action = action_required(app, session)
        if action is None:
            continue
        since = max(app.updated_at, session.updated_at) if session else app.updated_at
        out.append(
            Attention(
                application_id=app.id,
                action=action,
                job_title=job.title,
                company=job.company,
                since=since,
            )
        )
    return sorted(out, key=lambda a: a.since)
