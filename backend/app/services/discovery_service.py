"""User-facing job discovery and review.

Visibility rule (enforced here, in SQL, for every user-facing read): a job is shown only when
its match belongs to the user's *current* matching cycle, its score is >= the user's
``minimum_match_score``, and its company isn't excluded. Jobs the user added from a link are
shown whatever their score (they asked for them). Jobs the user already selected stay
reachable from the Selected view so an application in progress is never orphaned.
"""

import uuid
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import ColumnElement, Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.config import get_settings
from app.models import (
    Application,
    AuditEvent,
    Job,
    JobLink,
    JobMatch,
    JobPreference,
    JobReview,
)
from app.models.application import ApplicationStatus
from app.models.job import AvailabilityStatus, ReviewDecision
from app.models.mixins import utcnow


class DiscoveryView(StrEnum):
    TO_REVIEW = "to_review"
    SHORTLISTED = "shortlisted"
    SELECTED = "selected"
    REJECTED = "rejected"
    # Shortlisted or selected jobs that no longer take applications.
    CLOSED = "closed"
    # Applied for: submitted through ApplyWise, or marked "already applied" (elsewhere).
    APPLIED = "applied"


class DiscoverySort(StrEnum):
    SCORE = "score"
    NEWEST = "newest"
    POSTED = "posted"


class DiscoveryError(Exception):
    def __init__(self, message: str, *, code: str, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class JobNotVisible(Exception):
    pass


@dataclass
class DiscoveredJob:
    job: Job
    match: JobMatch
    review: JobReview | None
    application: "Application | None" = None
    from_link: bool = False


_SELECTED = (ReviewDecision.SELECTED, ReviewDecision.APPROVED_FOR_PREPARATION)
# Decisions that keep a job visible whatever its score (the user acted on it).
KEPT_DECISIONS = (ReviewDecision.SHORTLISTED, *_SELECTED, ReviewDecision.APPLIED)
_OPEN_ISH = (AvailabilityStatus.UNKNOWN, AvailabilityStatus.OPEN)
_CLOSED = (AvailabilityStatus.EXPIRED, AvailabilityStatus.UNAVAILABLE)


def _linked(user_id: uuid.UUID) -> ColumnElement[bool]:
    """The user added this job from a link."""
    return select(JobLink.id).where(JobLink.user_id == user_id, JobLink.job_id == Job.id).exists()


def _submitted(user_id: uuid.UUID) -> ColumnElement[bool]:
    """The user's application for this job was submitted."""
    return (
        select(Application.id)
        .where(
            Application.user_id == user_id,
            Application.job_id == Job.id,
            Application.status == ApplicationStatus.SUBMITTED,
        )
        .exists()
    )


def _visible_base(user_id: uuid.UUID) -> Select:  # type: ignore[type-arg]
    """Matches the user may see: current cycle, and at/above threshold and not excluded, or
    added by the user from a link, or shortlisted / selected / applied for (a raised threshold
    never hides a job the user acted on)."""
    return (
        select(Job, JobMatch, JobReview)
        .join(JobMatch, JobMatch.job_id == Job.id)
        .join(JobPreference, JobPreference.user_id == JobMatch.user_id)
        .outerjoin(
            JobReview, and_(JobReview.job_id == Job.id, JobReview.user_id == JobMatch.user_id)
        )
        .where(
            JobMatch.user_id == user_id,
            JobMatch.match_cycle == JobPreference.match_cycle,
            or_(
                and_(
                    JobMatch.overall_score >= JobPreference.minimum_match_score,
                    JobMatch.excluded.is_(False),
                ),
                _linked(user_id),
                JobReview.decision.in_(KEPT_DECISIONS),
            ),
        )
    )


def _apply_view(stmt: Select, view: DiscoveryView, user_id: uuid.UUID) -> Select:  # type: ignore[type-arg]
    if view == DiscoveryView.TO_REVIEW:
        # Not yet decided (or rejected on an older version of the listing), still plausibly
        # open, and not a duplicate of a listing the user already acted on.
        reviewed = aliased(JobReview)
        reviewed_job = aliased(Job)
        dup_reviewed = (
            select(reviewed.id)
            .join(reviewed_job, reviewed_job.id == reviewed.job_id)
            .where(
                reviewed.user_id == user_id,
                reviewed_job.dedupe_key == Job.dedupe_key,
                reviewed_job.id != Job.id,
            )
            .exists()
        )
        return stmt.where(
            or_(
                JobReview.id.is_(None),
                and_(
                    JobReview.decision == ReviewDecision.REJECTED,
                    JobReview.description_hash.is_distinct_from(Job.description_hash),
                ),
            ),
            or_(
                Job.availability_status.in_(_OPEN_ISH),
                # An old posting the user pasted is still worth reviewing.
                and_(Job.availability_status == AvailabilityStatus.STALE, _linked(user_id)),
            ),
            ~dup_reviewed,
        )
    if view == DiscoveryView.SHORTLISTED:
        return stmt.where(
            JobReview.decision == ReviewDecision.SHORTLISTED,
            Job.availability_status.not_in(_CLOSED),
        )
    if view == DiscoveryView.SELECTED:
        return stmt.where(
            JobReview.decision.in_(_SELECTED),
            Job.availability_status.not_in(_CLOSED),
            ~_submitted(user_id),
        )
    if view == DiscoveryView.CLOSED:
        return stmt.where(
            JobReview.decision.in_((ReviewDecision.SHORTLISTED, *_SELECTED)),
            Job.availability_status.in_(_CLOSED),
            ~_submitted(user_id),
        )
    if view == DiscoveryView.APPLIED:
        return stmt.where(
            or_(
                JobReview.decision == ReviewDecision.APPLIED,
                and_(JobReview.decision.in_(_SELECTED), _submitted(user_id)),
            )
        )
    return stmt.where(
        JobReview.decision == ReviewDecision.REJECTED,
        JobReview.description_hash.is_not_distinct_from(Job.description_hash),
    )


def _dedupe(stmt: Select) -> Select:  # type: ignore[type-arg]
    """One row per dedupe_key (the best-scoring copy)."""
    ranked = stmt.add_columns(
        func.row_number()
        .over(
            partition_by=Job.dedupe_key,
            order_by=(JobMatch.overall_score.desc(), Job.posted_at.desc().nulls_last()),
        )
        .label("rn")
    ).subquery()
    j = aliased(Job, ranked)
    m = aliased(JobMatch, ranked)
    r = aliased(JobReview, ranked)
    return select(j, m, r).where(ranked.c.rn == 1)


class DiscoveryService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list(
        self,
        user_id: uuid.UUID,
        *,
        view: DiscoveryView,
        sort: DiscoverySort,
        limit: int,
        offset: int,
    ) -> tuple[list[DiscoveredJob], int]:
        stmt = _dedupe(_apply_view(_visible_base(user_id), view, user_id))
        sub = stmt.subquery()
        total = (await self.db.execute(select(func.count()).select_from(sub))).scalar_one()
        j = aliased(Job, sub)
        m = aliased(JobMatch, sub)
        r = aliased(JobReview, sub)
        order = {
            DiscoverySort.SCORE: (m.overall_score.desc(), j.posted_at.desc().nulls_last()),
            DiscoverySort.NEWEST: (m.first_matched_at.desc(), m.overall_score.desc()),
            DiscoverySort.POSTED: (j.posted_at.desc().nulls_last(), m.overall_score.desc()),
        }[sort]
        rows = (
            await self.db.execute(
                select(j, m, r).order_by(*order, j.id).limit(limit).offset(offset)
            )
        ).all()
        found = [DiscoveredJob(job, match, review) for job, match, review in rows]
        await self._attach_applications(user_id, found)
        return found, total

    async def _attach_applications(self, user_id: uuid.UUID, found: "list[DiscoveredJob]") -> None:
        from app.services.application_service import ApplicationService

        apps = await ApplicationService(self.db, get_settings()).active_for_jobs(
            user_id, [d.job.id for d in found]
        )
        linked = set(
            (
                await self.db.execute(
                    select(JobLink.job_id).where(
                        JobLink.user_id == user_id, JobLink.job_id.in_([d.job.id for d in found])
                    )
                )
            ).scalars()
        )
        for d in found:
            d.application = apps.get(d.job.id)
            d.from_link = d.job.id in linked

    async def get(self, user_id: uuid.UUID, job_id: uuid.UUID) -> DiscoveredJob:
        row = (await self.db.execute(_visible_base(user_id).where(Job.id == job_id))).first()
        if row is None:
            # Selected jobs stay reachable even if the threshold is raised later.
            row = (
                await self.db.execute(
                    select(Job, JobMatch, JobReview)
                    .join(JobMatch, and_(JobMatch.job_id == Job.id, JobMatch.user_id == user_id))
                    .join(
                        JobReview,
                        and_(JobReview.job_id == Job.id, JobReview.user_id == user_id),
                    )
                    .where(Job.id == job_id, JobReview.decision.in_(KEPT_DECISIONS))
                )
            ).first()
        if row is None:
            raise JobNotVisible
        found = DiscoveredJob(*row)
        await self._attach_applications(user_id, [found])
        return found

    async def review(
        self, user_id: uuid.UUID, job_id: uuid.UUID, decision: ReviewDecision, notes: str | None
    ) -> DiscoveredJob:
        from app.services.application_service import ApplicationError, ApplicationService

        if decision == ReviewDecision.APPROVED_FOR_PREPARATION:
            raise DiscoveryError("Not available yet.", code="invalid_decision", status=422)
        found = await self.get(user_id, job_id)
        apps = ApplicationService(self.db, get_settings())
        review = found.review
        if review is None:
            review = JobReview(user_id=user_id, job_id=job_id, decision=decision)
            self.db.add(review)
        review.decision = decision
        review.applied_elsewhere = decision == ReviewDecision.APPLIED
        review.notes = notes
        review.description_hash = found.job.description_hash
        review.reviewed_at = utcnow()
        self.db.add(
            AuditEvent(
                user_id=user_id,
                action=f"job.{decision.value}",
                details={"job_id": str(job_id)},
            )
        )
        await self.db.flush()
        if decision == ReviewDecision.SELECTED:
            # Gate 1: selecting a job starts its application (tailoring begins).
            try:
                await apps.start(user_id, job_id)
            except ApplicationError as err:
                await self.db.rollback()
                raise DiscoveryError(str(err), code=err.code, status=err.status) from err
        elif decision == ReviewDecision.APPLIED:
            if found.application and found.application.status == ApplicationStatus.SUBMITTED:
                await self.db.rollback()
                raise DiscoveryError(
                    "You already submitted this application through ApplyWise.",
                    code="submitted",
                )
            await apps.cancel_active(user_id, reason="applied_elsewhere", job_id=job_id)
        else:
            await apps.cancel_active(user_id, reason="job_unselected", job_id=job_id)
        await self.db.commit()
        return await self.get(user_id, job_id)

    async def clear_review(self, user_id: uuid.UUID, job_id: uuid.UUID) -> None:
        review = (
            await self.db.execute(
                select(JobReview).where(JobReview.user_id == user_id, JobReview.job_id == job_id)
            )
        ).scalar_one_or_none()
        if review is not None:
            from app.services.application_service import ApplicationService

            await ApplicationService(self.db, get_settings()).cancel_active(
                user_id, reason="job_unselected", job_id=job_id
            )
            await self.db.delete(review)
            self.db.add(
                AuditEvent(
                    user_id=user_id, action="job.review_cleared", details={"job_id": str(job_id)}
                )
            )
            await self.db.commit()

    async def counts(self, user_id: uuid.UUID) -> dict[str, int]:
        out = {}
        for view in DiscoveryView:
            stmt = _dedupe(_apply_view(_visible_base(user_id), view, user_id)).subquery()
            out[view.value] = (
                await self.db.execute(select(func.count()).select_from(stmt))
            ).scalar_one()
        return out

    async def scored_below_threshold(self, user_id: uuid.UUID) -> int:
        """How many current matches are hidden by the threshold (count only, never the jobs)."""
        return (
            await self.db.execute(
                select(func.count())
                .select_from(JobMatch)
                .join(JobPreference, JobPreference.user_id == JobMatch.user_id)
                .where(
                    JobMatch.user_id == user_id,
                    JobMatch.match_cycle == JobPreference.match_cycle,
                    JobMatch.overall_score < JobPreference.minimum_match_score,
                    JobMatch.excluded.is_(False),
                )
            )
        ).scalar_one()
