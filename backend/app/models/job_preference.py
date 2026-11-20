import uuid
from datetime import datetime, time
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Time, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.mixins import Timestamps, UUIDPrimaryKey


class JobPreference(UUIDPrimaryKey, Timestamps, Base):
    """A user's job criteria, visibility threshold and discovery schedule (one row per user)."""

    __tablename__ = "job_preferences"
    __table_args__ = (
        CheckConstraint("minimum_match_score BETWEEN 0 AND 100", name="minimum_match_score_range"),
        CheckConstraint("ingestion_interval_hours IN (3, 6, 12, 24)", name="interval_valid"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    # Validated by app.schemas.job_preference.JobCriteria. Never contains protected
    # characteristics (those live, encrypted, in application_answers and are never matched on).
    preferences_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    # Jobs scoring below this are excluded from discovery and review results (server-side).
    minimum_match_score: Mapped[int] = mapped_column(
        Integer, nullable=False, default=60, server_default=text("60")
    )

    # Discovery schedule: every N hours, anchored at preferred_time in the user's timezone.
    ingestion_interval_hours: Mapped[int] = mapped_column(
        Integer, nullable=False, default=24, server_default=text("24")
    )
    preferred_time: Mapped[time] = mapped_column(
        Time, nullable=False, default=time(8, 0), server_default=text("'08:00'")
    )
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="UTC", server_default=text("'UTC'")
    )
    next_discovery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_discovery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Catalog import time up to which jobs have been matched for this user.
    discovery_cursor: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Bumped whenever criteria or the active resume change; matches from older cycles are
    # invalid and hidden. matched_cycle = last cycle whose full rescoring finished.
    match_cycle: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    matched_cycle: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    matching_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    matching_error: Mapped[str | None] = mapped_column(String(500))
