"""Run callbacks only after the current transaction commits.

Used to enqueue Celery work that depends on just-written rows: dispatching earlier could let a
worker read the old state, and dispatching on a rolled-back transaction would act on nothing.
"""

from collections.abc import Callable

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.logging import get_logger

log = get_logger(__name__)
_KEY = "after_commit_callbacks"


def call_after_commit(db: AsyncSession, fn: Callable[[], None]) -> None:
    db.sync_session.info.setdefault(_KEY, []).append(fn)


@event.listens_for(Session, "after_commit")
def _run_callbacks(session: Session) -> None:
    for fn in session.info.pop(_KEY, []):
        try:
            fn()
        except Exception as exc:  # never break the request after a successful commit
            log.warning("after_commit_callback_failed", error=type(exc).__name__)


@event.listens_for(Session, "after_rollback")
def _drop_callbacks(session: Session) -> None:
    session.info.pop(_KEY, None)
