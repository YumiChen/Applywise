import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditEvent, JobPreference, Resume
from app.models.mixins import utcnow
from app.schemas.job_preference import (
    JobCriteria,
    JobPreferencesIn,
    JobPreferencesOut,
    MatchingStatus,
    Schedule,
)
from app.services.discovery_schedule import next_run_after
from app.services.workflow_reset import on_career_profile_changed, start_new_matching_cycle

# A run that hasn't finished in this long is considered dead and may be retried.
MATCHING_STALE_AFTER = timedelta(minutes=30)


class PreferenceError(Exception):
    def __init__(self, message: str, *, code: str, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


async def has_active_resume(db: AsyncSession, user_id: uuid.UUID) -> bool:
    return (
        await db.execute(
            select(Resume.id).where(Resume.user_id == user_id, Resume.is_active.is_(True))
        )
    ).first() is not None


def matching_status(prefs: JobPreference | None, has_resume: bool) -> MatchingStatus:
    if prefs is None or not prefs.preferences_json:
        return MatchingStatus.NOT_CONFIGURED
    if not has_resume:
        return MatchingStatus.NEEDS_RESUME
    if prefs.matching_error and prefs.matched_cycle >= prefs.match_cycle:
        return MatchingStatus.FAILED
    if prefs.matched_cycle < prefs.match_cycle or prefs.matching_started_at is not None:
        return MatchingStatus.IN_PROGRESS
    return MatchingStatus.READY


class PreferenceService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get_row(self, user_id: uuid.UUID, *, lock: bool = False) -> JobPreference | None:
        stmt = select(JobPreference).where(JobPreference.user_id == user_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get(self, user_id: uuid.UUID) -> JobPreferencesOut:
        prefs = await self.get_row(user_id)
        return self._out(prefs, await has_active_resume(self.db, user_id))

    def _out(self, prefs: JobPreference | None, has_resume: bool) -> JobPreferencesOut:
        if prefs is None:
            return JobPreferencesOut(
                configured=False,
                criteria=None,
                minimum_match_score=60,
                schedule=Schedule(),
                next_discovery_at=None,
                last_discovery_at=None,
                matching_status=MatchingStatus.NOT_CONFIGURED,
            )
        configured = bool(prefs.preferences_json)
        return JobPreferencesOut(
            configured=configured,
            criteria=JobCriteria.model_validate(prefs.preferences_json) if configured else None,
            minimum_match_score=prefs.minimum_match_score,
            schedule=Schedule(
                interval_hours=prefs.ingestion_interval_hours,
                preferred_time=prefs.preferred_time,
                timezone=prefs.timezone,
            ),
            next_discovery_at=prefs.next_discovery_at,
            last_discovery_at=prefs.last_discovery_at,
            matching_status=matching_status(prefs, has_resume),
            matching_error=prefs.matching_error,
            updated_at=prefs.updated_at,
        )

    async def save(self, user_id: uuid.UUID, body: JobPreferencesIn) -> JobPreferencesOut:
        prefs = await self.get_row(user_id, lock=True)
        new_criteria = body.criteria.model_dump(mode="json")
        first_time = prefs is None or not prefs.preferences_json
        criteria_changed = first_time or prefs.preferences_json != new_criteria  # type: ignore[union-attr]
        if criteria_changed and not first_time and not body.confirm_workflow_reset:
            raise PreferenceError(
                "Changing your job preferences resets your current matching workflow.",
                code="confirmation_required",
            )
        if prefs is None:
            prefs = JobPreference(user_id=user_id, preferences_json={})
            self.db.add(prefs)

        threshold_changed = prefs.minimum_match_score != body.minimum_match_score
        schedule = body.schedule
        schedule_changed = (
            prefs.ingestion_interval_hours != schedule.interval_hours
            or prefs.preferred_time != schedule.preferred_time
            or prefs.timezone != schedule.timezone
        )
        prefs.preferences_json = new_criteria
        # Threshold is a visibility rule: applied by the discovery query, no re-scoring needed.
        prefs.minimum_match_score = body.minimum_match_score
        prefs.ingestion_interval_hours = schedule.interval_hours
        prefs.preferred_time = schedule.preferred_time
        prefs.timezone = schedule.timezone
        if schedule_changed or prefs.next_discovery_at is None:
            prefs.next_discovery_at = next_run_after(
                utcnow(), schedule.interval_hours, schedule.preferred_time, schedule.timezone
            )
        await self.db.flush()

        if threshold_changed and not first_time:
            self.db.add(
                AuditEvent(
                    user_id=user_id,
                    action="preferences.threshold_changed",
                    details={"minimum_match_score": body.minimum_match_score},
                )
            )
        if criteria_changed:
            if first_time:
                self.db.add(AuditEvent(user_id=user_id, action="preferences.created", details={}))
                await self.db.flush()
                # New demand: scan recent listings for this user, then score everything.
                await start_new_matching_cycle(self.db, user_id, backfill=True)
            else:
                await on_career_profile_changed(self.db, user_id, reason="preferences_changed")
        await self.db.commit()
        await self.db.refresh(prefs)
        return self._out(prefs, await has_active_resume(self.db, user_id))
