"""Single integration point for "the user's career profile or preferences changed".

The UI must obtain explicit confirmation before calling ``on_career_profile_changed``. It:

* records the reset in the audit log,
* starts a new matching cycle: every existing match is invalidated (hidden immediately) and all
  jobs are re-scored with the new resume/preferences,
* cancels in-progress applications (their history and tailored resumes are kept; submitted
  applications, from milestone 7, are never touched).
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditEvent, JobPreference
from app.utils.after_commit import call_after_commit


async def start_new_matching_cycle(
    db: AsyncSession, user_id: uuid.UUID, *, backfill: bool = False
) -> bool:
    """Invalidate current matches and queue a full re-score (after commit).

    Returns False when the user has no saved preferences yet (nothing to match against).
    """
    prefs = (
        await db.execute(
            select(JobPreference).where(JobPreference.user_id == user_id).with_for_update()
        )
    ).scalar_one_or_none()
    if prefs is None or not prefs.preferences_json:
        return False
    prefs.match_cycle += 1
    prefs.matching_error = None
    await db.flush()

    def _enqueue() -> None:
        from app.workers import dispatch

        dispatch.start_discovery(user_id, backfill=backfill, full=True)

    call_after_commit(db, _enqueue)
    return True


async def on_career_profile_changed(db: AsyncSession, user_id: uuid.UUID, *, reason: str) -> None:
    db.add(
        AuditEvent(user_id=user_id, action="workflow.reset_requested", details={"reason": reason})
    )
    await db.flush()
    from app.config import get_settings
    from app.services.application_service import ApplicationService

    await ApplicationService(db, get_settings()).cancel_active(
        user_id, reason="career_profile_changed"
    )
    await start_new_matching_cycle(db, user_id, backfill=reason == "preferences_changed")
