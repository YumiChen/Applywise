"""Cloud browser sessions that fill in an application's form (milestone 5).

A session is one provider browser (with the agent's conversation) for one application. Who may
act in it is the ``control`` state:

* ``resuming`` — the AI has been asked to act; a worker is starting its run;
* ``ai``       — the agent's run is in progress;
* ``waiting``  — the agent stopped (form filled, or it needs the user); nobody is acting;
* ``user``     — the user has taken over in Live View; the agent never acts in this state.

The Live View URL is a credential (anyone holding it can control the browser), so it is never
stored here: it lives encrypted in Redis for the browser's lifetime (see ``live_view``).
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, Numeric, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.mixins import Timestamps, UUIDPrimaryKey


class BrowserSessionStatus(StrEnum):
    ACTIVE = "active"
    ENDED = "ended"


class BrowserControl(StrEnum):
    RESUMING = "resuming"
    AI = "ai"
    WAITING = "waiting"
    USER = "user"


C = BrowserControl
CONTROL_TRANSITIONS: dict[BrowserControl, frozenset[BrowserControl]] = {
    C.RESUMING: frozenset({C.AI, C.USER, C.WAITING}),
    C.AI: frozenset({C.WAITING, C.USER}),
    C.WAITING: frozenset({C.USER, C.RESUMING}),
    C.USER: frozenset({C.RESUMING, C.WAITING}),
}


def can_change_control(current: str, new: str) -> bool:
    return BrowserControl(new) in CONTROL_TRANSITIONS[BrowserControl(current)]


class BrowserSession(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "browser_sessions"
    __table_args__ = (
        # One open browser per application.
        Index(
            "uq_browser_sessions_one_active_per_application",
            "application_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index("ix_browser_sessions_status", "status"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    control: Mapped[str] = mapped_column(String(16), nullable=False)

    # Provider identifiers (useless without the provider API key).
    provider_session_id: Mapped[str | None] = mapped_column(String(128))
    provider_browser_id: Mapped[str | None] = mapped_column(String(128))
    # File store holding the documents the agent uploads (resume, cover letter PDFs).
    provider_workspace_id: Mapped[str | None] = mapped_column(String(128))
    # [{kind: resume|cover_letter, name, path}] — deleted from the provider when the session ends.
    uploaded_files: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    current_run_id: Mapped[str | None] = mapped_column(String(128))
    run_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Cursor into the current run's event stream.
    events_after: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    run_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # The user's note for the next run ("hand back to AI"), cleared once the run starts.
    pending_note: Mapped[str | None] = mapped_column(String(1000))

    # The agent's last report:
    # form_filled | needs_sign_in | needs_user | needs_cover_letter | job_closed | blocked |
    # no_form.
    outcome: Mapped[str | None] = mapped_column(String(32))
    report: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    error: Mapped[str | None] = mapped_column(String(500))
    # Costs in USD. The agent's model cost is summed per run; the browser's time (including
    # keep-alive idle time) and proxy traffic are billed per session and refreshed from the
    # provider after each run and when the browser closes.
    agent_cost_usd: Mapped[float] = mapped_column(Numeric(10, 4), nullable=False, default=0)
    browser_cost_usd: Mapped[float] = mapped_column(Numeric(10, 4), nullable=False, default=0)
    proxy_cost_usd: Mapped[float] = mapped_column(Numeric(10, 4), nullable=False, default=0)

    last_polled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the provider closes the idle browser (keep-alive after the agent's last activity).
    live_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # stopped_by_user | agent_failed | expired | time_limit | application_closed | ...
    end_reason: Mapped[str | None] = mapped_column(String(64))
    # Set once the provider confirmed the browser is closed (retried by reconciliation).
    provider_stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stop_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
