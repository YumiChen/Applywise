"""Enqueue discovery work. Kept separate from tasks so services and tests can swap it."""

import uuid


def start_discovery(user_id: uuid.UUID, *, backfill: bool, full: bool) -> None:
    """Optionally import recent listings for this user's preferences, then (re)score."""
    from celery import chain

    from app.workers.tasks import ingest_for_user, run_matching

    if backfill:
        chain(ingest_for_user.si(str(user_id)), run_matching.si(str(user_id), full)).apply_async()
    else:
        run_matching.delay(str(user_id), full)


def start_tailoring(application_id: uuid.UUID) -> None:
    """Write the tailored resume for a queued application."""
    from app.workers.tasks import tailor_resume

    tailor_resume.delay(str(application_id))


def advance_browser(session_id: uuid.UUID) -> None:
    """Move a browser session forward (start/follow the agent's run)."""
    from app.workers.tasks import advance_browser_session

    advance_browser_session.delay(str(session_id))


def stop_browser(session_id: uuid.UUID) -> None:
    """Close an ended session's browser at the provider."""
    from app.workers.tasks import stop_browser_session

    stop_browser_session.delay(str(session_id))


def start_cover_letter(application_id: uuid.UUID) -> None:
    """Write the cover letter the employer's form asked for."""
    from app.workers.tasks import write_cover_letter

    write_cover_letter.delay(str(application_id))


def read_job_link(link_id: uuid.UUID) -> None:
    """Read a pasted job link, then score and place its job."""
    from app.workers.tasks import read_job_link as _read

    _read.delay(str(link_id))
