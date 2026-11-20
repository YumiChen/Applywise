"""Application lifecycle: selection -> tailoring -> tailored-resume approval -> filling the
form in a cloud browser (``app.services.browser``) -> review and submission (M7).

All status changes go through :meth:`ApplicationService._transition`, which checks the state
machine in ``app.models.application`` and appends a ``job_events`` row in the same transaction.
"""

import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.logging import get_logger
from app.models import Application, AuditEvent, Job, JobEvent, JobReview, Resume
from app.models.application import (
    ACTIVE_STATUSES,
    IN_PROGRESS_STATUSES,
    ApplicationStatus,
    can_transition,
)
from app.models.job import ReviewDecision
from app.models.mixins import utcnow
from app.models.resume import ApprovalStatus, ExtractionStatus, ResumeKind, ResumeSource
from app.schemas.structured_resume import StructuredResume
from app.services import tailoring
from app.services.llm_service import (
    LLMCallError,
    LLMNotConfiguredError,
    LLMService,
    LLMTask,
    resolve_model_spec,
)
from app.services.resume_service import next_resume_version
from app.utils.after_commit import call_after_commit
from app.utils.documents import ValidatedFile, extract_links
from app.utils.storage import get_storage

log = get_logger(__name__)
S = ApplicationStatus
STUCK_TAILORING_AFTER = timedelta(minutes=15)
_SELECTED = (ReviewDecision.SELECTED, ReviewDecision.APPROVED_FOR_PREPARATION)


class ApplicationError(Exception):
    def __init__(self, message: str, *, code: str, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class ApplicationNotFound(Exception):
    pass


@dataclass
class ApplicationView:
    application: Application
    job: Job
    tailored: Resume | None
    master: Resume | None


def _enqueue_tailoring(db: AsyncSession, application_id: uuid.UUID) -> None:
    def _send() -> None:
        from app.workers import dispatch

        dispatch.start_tailoring(application_id)

    call_after_commit(db, _send)


def add_event(
    db: AsyncSession,
    app: Application,
    event_type: str,
    *,
    actor: str,
    from_status: str | None = None,
    to_status: str | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    db.add(
        JobEvent(
            user_id=app.user_id,
            application_id=app.id,
            event_type=event_type,
            actor=actor,
            from_status=from_status,
            to_status=to_status,
            data=data or {},
        )
    )


def transition(
    db: AsyncSession,
    app: Application,
    new: ApplicationStatus,
    event_type: str,
    *,
    actor: str,
    data: dict[str, Any] | None = None,
) -> None:
    if not can_transition(app.status, new):
        raise ApplicationError(
            "This application has moved on. Refresh to see its current state.",
            code="invalid_transition",
        )
    old = app.status
    app.status = new
    add_event(db, app, event_type, actor=actor, from_status=old, to_status=new.value, data=data)


def _tailored_label(master: Resume, job: Job) -> str:
    where = f" at {job.company}" if job.company else ""
    return f"{master.label} — {job.title}{where}"[:200]


async def _link_addresses(db: AsyncSession, master: Resume) -> list[str]:
    """Web addresses in the master's source: its text, and the hyperlinks of the uploaded file
    it came from (found through its version history). Best effort."""
    addresses = tailoring.find_addresses(master.extracted_text or "")
    resume: Resume | None = master
    for _ in range(20):
        if resume is None or resume.storage_path:
            break
        resume = await db.get(Resume, resume.source_resume_id) if resume.source_resume_id else None
    if resume is not None and resume.storage_path and resume.mime_type:
        try:
            data = await get_storage().get(resume.storage_path)
        except Exception:  # noqa: BLE001 - a missing file only means no extra links
            log.warning("tailoring_links_unavailable", resume_id=str(resume.id))
        else:
            file = ValidatedFile(resume.filename or "", "", resume.mime_type, data)
            addresses += [a for a in extract_links(file) if a not in addresses]
    return addresses


async def _new_tailored_resume(
    db: AsyncSession,
    app: Application,
    master: Resume,
    job: Job,
    content: dict[str, Any],
    *,
    generated_by: str,
) -> Resume:
    addresses = await _link_addresses(db, master)
    content = tailoring.with_link_addresses(content, addresses)
    source_text = tailoring.grounding_source(master.structured_content or {}, addresses)
    resume = Resume(
        user_id=app.user_id,
        label=_tailored_label(master, job),
        resume_kind=ResumeKind.JOB_TAILORED,
        source=ResumeSource.TAILORED,
        version=await next_resume_version(db, app.user_id),
        approval_status=ApprovalStatus.DRAFT,
        source_resume_id=master.id,
        # The text edits are checked against: the master as approved.
        extracted_text=source_text,
        structured_content=content,
        extraction_status=ExtractionStatus.NOT_APPLICABLE,
        extraction_warnings=tailoring.check_tailored(content, source_text),
        generated_by=generated_by,
    )
    db.add(resume)
    await db.flush()
    return resume


async def _retire_draft(db: AsyncSession, app: Application) -> None:
    """A replaced tailored draft is kept (superseded) for the application's history."""
    if app.tailored_resume_id is None:
        return
    old = await db.get(Resume, app.tailored_resume_id)
    if old is not None and old.approval_status == ApprovalStatus.DRAFT:
        old.approval_status = ApprovalStatus.SUPERSEDED


class ApplicationService:
    def __init__(self, db: AsyncSession, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    def _ai_enabled(self) -> bool:
        return LLMService(self.settings, self.db).is_enabled(LLMTask.RESUME_TAILORING)

    # --- Queries -------------------------------------------------------------------------------

    async def _get(
        self, user_id: uuid.UUID, app_id: uuid.UUID, *, lock: bool = False
    ) -> Application:
        stmt = select(Application).where(Application.id == app_id, Application.user_id == user_id)
        if lock:
            stmt = stmt.with_for_update()
        app = (await self.db.execute(stmt)).scalar_one_or_none()
        if app is None:
            raise ApplicationNotFound
        return app

    async def view(self, user_id: uuid.UUID, app_id: uuid.UUID) -> ApplicationView:
        app = await self._get(user_id, app_id)
        job = await self.db.get(Job, app.job_id)
        assert job is not None  # FK cascade removes applications with their job
        tailored = (
            await self.db.get(Resume, app.tailored_resume_id) if app.tailored_resume_id else None
        )
        master = await self.db.get(Resume, app.master_resume_id) if app.master_resume_id else None
        return ApplicationView(app, job, tailored, master)

    async def list_for_user(self, user_id: uuid.UUID) -> list[tuple[Application, Job]]:
        rows = await self.db.execute(
            select(Application, Job)
            .join(Job, Job.id == Application.job_id)
            .where(Application.user_id == user_id)
            .order_by(Application.updated_at.desc())
        )
        return [(a, j) for a, j in rows.all()]

    async def events(self, user_id: uuid.UUID, app_id: uuid.UUID, after: int = 0) -> list[JobEvent]:
        await self._get(user_id, app_id)
        rows = await self.db.execute(
            select(JobEvent)
            .where(JobEvent.application_id == app_id, JobEvent.id > after)
            .order_by(JobEvent.id)
        )
        return list(rows.scalars())

    async def active_for_jobs(
        self, user_id: uuid.UUID, job_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, Application]:
        if not job_ids:
            return {}
        rows = await self.db.execute(
            select(Application).where(
                Application.user_id == user_id,
                Application.job_id.in_(job_ids),
                Application.status.in_(ACTIVE_STATUSES),
            )
        )
        return {a.job_id: a for a in rows.scalars()}

    # --- Gate 1: job selection starts an application -------------------------------------------

    async def start(self, user_id: uuid.UUID, job_id: uuid.UUID) -> Application:
        """Start (or return) the in-progress application for a selected job. No commit."""
        existing = (await self.active_for_jobs(user_id, [job_id])).get(job_id)
        if existing is not None:
            return existing
        review = (
            await self.db.execute(
                select(JobReview).where(JobReview.user_id == user_id, JobReview.job_id == job_id)
            )
        ).scalar_one_or_none()
        if review is None or review.decision not in _SELECTED:
            raise ApplicationError("Select this job before applying.", code="not_selected")
        master = (
            await self.db.execute(
                select(Resume).where(Resume.user_id == user_id, Resume.is_active.is_(True))
            )
        ).scalar_one_or_none()
        if master is None:
            raise ApplicationError(
                "Approve a resume before applying.", code="needs_resume", status=409
            )
        job = await self.db.get(Job, job_id)
        if job is None:
            raise ApplicationNotFound

        ai = self._ai_enabled()
        app = Application(
            user_id=user_id,
            job_id=job_id,
            status=S.TAILORING_QUEUED if ai else S.RESUME_REVIEW,
            master_resume_id=master.id,
            selected_at=review.reviewed_at,
        )
        self.db.add(app)
        await self.db.flush()
        add_event(
            self.db,
            app,
            "application.created",
            actor="user",
            to_status=app.status,
            data={"job_id": str(job_id), "master_resume_id": str(master.id)},
        )
        if ai:
            _enqueue_tailoring(self.db, app.id)
        else:
            await self._manual_draft(app, master, job, reason="ai_disabled")
        self.db.add(
            AuditEvent(
                user_id=user_id,
                action="application.created",
                details={"application_id": str(app.id), "job_id": str(job_id)},
            )
        )
        return app

    async def _manual_draft(
        self, app: Application, master: Resume, job: Job, *, reason: str
    ) -> None:
        resume = await _new_tailored_resume(
            self.db, app, master, job, dict(master.structured_content or {}), generated_by="user"
        )
        app.tailored_resume_id = resume.id
        add_event(
            self.db,
            app,
            "tailoring.manual",
            actor="user" if reason == "user_choice" else "system",
            data={"resume_id": str(resume.id), "reason": reason},
        )

    # --- Tailoring control --------------------------------------------------------------------

    async def tailor(self, user_id: uuid.UUID, app_id: uuid.UUID, *, mode: str) -> Application:
        """Regenerate with AI, or start from a copy of the master to tailor by hand."""
        app = await self._get(user_id, app_id, lock=True)
        if app.status not in (S.RESUME_REVIEW, S.TAILORING_FAILED):
            raise ApplicationError(
                "The resume can only be re-tailored before it's approved.", code="invalid_state"
            )
        master = await self.db.get(Resume, app.master_resume_id) if app.master_resume_id else None
        job = await self.db.get(Job, app.job_id)
        if master is None or job is None:
            raise ApplicationError(
                "The resume this application started from no longer exists.", code="no_master"
            )
        if mode == "ai":
            if not self._ai_enabled():
                raise ApplicationError(
                    "AI tailoring isn't configured on this server.", code="ai_disabled"
                )
            await _retire_draft(self.db, app)
            app.tailored_resume_id = None
            app.error = None
            transition(self.db, app, S.TAILORING_QUEUED, "tailoring.requested", actor="user")
            _enqueue_tailoring(self.db, app.id)
        else:
            await _retire_draft(self.db, app)
            app.error = None
            if app.status != S.RESUME_REVIEW:
                transition(
                    self.db, app, S.RESUME_REVIEW, "tailoring.manual_requested", actor="user"
                )
            await self._manual_draft(app, master, job, reason="user_choice")
        await self.db.commit()
        return app

    # --- Gate 2: tailored-resume approval ------------------------------------------------------

    async def approve_resume(
        self, user_id: uuid.UUID, app_id: uuid.UUID, *, acknowledge_warnings: bool
    ) -> Application:
        app = await self._get(user_id, app_id, lock=True)
        if app.status != S.RESUME_REVIEW or app.tailored_resume_id is None:
            raise ApplicationError(
                "There's no tailored resume waiting for approval.", code="invalid_state"
            )
        resume = (
            await self.db.execute(
                select(Resume).where(Resume.id == app.tailored_resume_id).with_for_update()
            )
        ).scalar_one()
        if resume.approval_status != ApprovalStatus.DRAFT:
            raise ApplicationError("This resume is already approved.", code="not_draft")
        content = StructuredResume.model_validate(resume.structured_content or {})
        if not (content.full_name or content.experience or content.skills):
            raise ApplicationError("The tailored resume is empty.", code="empty")
        if tailoring.needs_acknowledgment(resume.extraction_warnings) and not acknowledge_warnings:
            raise ApplicationError(
                "Some items aren't in your approved resume. Check them, then confirm.",
                code="warnings_unacknowledged",
            )
        now = utcnow()
        resume.approval_status = ApprovalStatus.APPROVED
        resume.approved_at = now
        app.resume_approved_at = now
        transition(
            self.db,
            app,
            S.READY,
            "resume.approved",
            actor="user",
            data={
                "resume_id": str(resume.id),
                "warnings": len(resume.extraction_warnings),
                "acknowledged_warnings": acknowledge_warnings,
            },
        )
        self.db.add(
            AuditEvent(
                user_id=user_id,
                action="application.resume_approved",
                details={"application_id": str(app.id), "resume_id": str(resume.id)},
            )
        )
        await self.db.commit()
        return app

    async def new_resume_version(self, user_id: uuid.UUID, app_id: uuid.UUID) -> Application:
        """Approved tailored resumes are immutable: editing makes a new draft to re-approve."""
        app = await self._get(user_id, app_id, lock=True)
        if app.status != S.READY or app.tailored_resume_id is None:
            raise ApplicationError(
                "Only an approved tailored resume can be revised.", code="invalid_state"
            )
        current = await self.db.get(Resume, app.tailored_resume_id)
        assert current is not None
        draft = Resume(
            user_id=user_id,
            label=current.label,
            resume_kind=ResumeKind.JOB_TAILORED,
            source=ResumeSource.NEW_VERSION,
            version=await next_resume_version(self.db, user_id),
            approval_status=ApprovalStatus.DRAFT,
            source_resume_id=current.source_resume_id,
            extracted_text=current.extracted_text,
            structured_content=current.structured_content,
            extraction_status=ExtractionStatus.NOT_APPLICABLE,
            extraction_warnings=current.extraction_warnings,
            generated_by=current.generated_by,
        )
        self.db.add(draft)
        await self.db.flush()
        current.approval_status = ApprovalStatus.SUPERSEDED
        app.tailored_resume_id = draft.id
        app.resume_approved_at = None
        # The cover letter was written from the old version.
        app.cover_letter_status = None
        app.cover_letter = None
        app.cover_letter_error = None
        app.cover_letter_approved_at = None
        transition(
            self.db,
            app,
            S.RESUME_REVIEW,
            "resume.new_version",
            actor="user",
            data={"resume_id": str(draft.id), "from": str(current.id)},
        )
        await self.db.commit()
        return app

    # --- Cancellation -----------------------------------------------------------------------------

    async def _cancel(self, app: Application, reason: str, actor: str) -> None:
        from app.services.browser.session_service import end_for_application

        await end_for_application(self.db, app, reason=f"application_{reason}", actor=actor)
        app.cancelled_at = utcnow()
        app.cancel_reason = reason
        transition(
            self.db, app, S.CANCELLED, "application.cancelled", actor=actor, data={"reason": reason}
        )

    async def cancel(self, user_id: uuid.UUID, app_id: uuid.UUID) -> Application:
        app = await self._get(user_id, app_id, lock=True)
        if app.status == S.CANCELLED:
            return app
        if app.status == S.SUBMITTED:
            raise ApplicationError(
                "This application was already submitted to the employer.", code="submitted"
            )
        await self._cancel(app, "user_cancelled", "user")
        self.db.add(
            AuditEvent(
                user_id=user_id,
                action="application.cancelled",
                details={"application_id": str(app.id), "reason": "user_cancelled"},
            )
        )
        await self.db.commit()
        return app

    async def mark_submitted(self, user_id: uuid.UUID, app_id: uuid.UUID) -> Application:
        """The user submitted the application themselves (in the browser, or on the employer's
        site): record it, and close the browser if one is open."""
        from app.services.browser.session_service import end_for_application

        app = await self._get(user_id, app_id, lock=True)
        if app.status == S.SUBMITTED:
            return app
        if not can_transition(app.status, S.SUBMITTED):
            raise ApplicationError(
                "This application can't be marked as submitted now."
                + (" It was cancelled." if app.status == S.CANCELLED else " Wait for the resume."),
                code="invalid_status",
            )
        await end_for_application(self.db, app, reason="submitted", actor="user")
        app.submitted_at = utcnow()
        app.submitted_by = "user"
        transition(
            self.db, app, S.SUBMITTED, "application.submitted", actor="user", data={"by": "user"}
        )
        self.db.add(
            AuditEvent(
                user_id=user_id,
                action="application.submitted",
                details={"application_id": str(app.id), "by": "user"},
            )
        )
        await self.db.commit()
        return app

    async def cancel_active(
        self, user_id: uuid.UUID, *, reason: str, job_id: uuid.UUID | None = None
    ) -> int:
        """Cancel in-progress applications (all, or one job's). History is kept. No commit."""
        stmt = (
            select(Application)
            .where(Application.user_id == user_id, Application.status.in_(IN_PROGRESS_STATUSES))
            .with_for_update()
        )
        if job_id is not None:
            stmt = stmt.where(Application.job_id == job_id)
        apps = list((await self.db.execute(stmt)).scalars())
        for app in apps:
            await self._cancel(
                app, reason, "system" if reason == "career_profile_changed" else "user"
            )
        if apps:
            await self.db.flush()
        return len(apps)


# --- Worker side ----------------------------------------------------------------------------


async def run_tailoring(db: AsyncSession, settings: Settings, app_id: uuid.UUID) -> str:
    """Write the tailored resume for a queued application. Idempotent; returns the status."""
    claimed = await db.execute(
        update(Application)
        .where(Application.id == app_id, Application.status == S.TAILORING_QUEUED)
        .values(status=S.TAILORING, tailoring_started_at=utcnow())
        .returning(Application.user_id)
    )
    if claimed.first() is None:
        await db.rollback()
        return "skipped"
    app = (await db.execute(select(Application).where(Application.id == app_id))).scalar_one()
    add_event(
        db,
        app,
        "tailoring.started",
        actor="system",
        from_status=S.TAILORING_QUEUED,
        to_status=S.TAILORING,
    )
    await db.commit()

    master = await db.get(Resume, app.master_resume_id) if app.master_resume_id else None
    job = await db.get(Job, app.job_id)
    llm = LLMService(settings, db)
    content: dict[str, Any] | None = None
    error: str | None = None
    changes: list[str] = []
    if master is None or job is None:
        error = "The resume or job this application started from no longer exists."
    else:
        try:
            plan = await llm.structured_output(
                task=LLMTask.RESUME_TAILORING,
                schema=tailoring.TailoringPlan,
                system_prompt=tailoring.SYSTEM_PROMPT,
                user_prompt=tailoring.build_prompt(job, master.structured_content or {}),
                prompt_version=tailoring.PROMPT_VERSION,
                user_id=app.user_id,
            )
        except LLMNotConfiguredError:
            error = "AI tailoring isn't configured. You can tailor the resume yourself."
        except LLMCallError as exc:
            error = f"{exc} You can retry, or tailor the resume yourself."
        else:
            content = tailoring.apply_plan(master.structured_content or {}, plan)
            changes = [" ".join(c.split())[:300] for c in plan.changes[:10] if c.strip()]

    # The user may have cancelled while the model was working.
    app = (
        await db.execute(select(Application).where(Application.id == app_id).with_for_update())
    ).scalar_one()
    if app.status != S.TAILORING:
        await db.commit()  # keep the llm_runs record
        return app.status
    if content is None or master is None or job is None:
        app.error = (error or "Tailoring failed.")[:500]
        transition(db, app, S.TAILORING_FAILED, "tailoring.failed", actor="system")
    else:
        spec = resolve_model_spec(settings, LLMTask.RESUME_TAILORING)
        resume = await _new_tailored_resume(
            db, app, master, job, content, generated_by=f"llm:{spec}/{tailoring.PROMPT_VERSION}"
        )
        app.tailored_resume_id = resume.id
        app.error = None
        transition(
            db,
            app,
            S.RESUME_REVIEW,
            "tailoring.completed",
            actor="ai",
            data={
                "resume_id": str(resume.id),
                "warnings": len(resume.extraction_warnings),
                "changes": changes,
            },
        )
    await db.commit()
    log.info("tailoring_finished", application_id=str(app_id), status=app.status)
    return app.status


async def requeue_stuck_tailoring(db: AsyncSession) -> list[uuid.UUID]:
    """Applications whose tailoring was lost (worker crash, lost message): queue them again."""
    cutoff = utcnow() - STUCK_TAILORING_AFTER
    stuck = list(
        (
            await db.execute(
                select(Application)
                .where(
                    (
                        (Application.status == S.TAILORING)
                        & (Application.tailoring_started_at < cutoff)
                    )
                    | (
                        (Application.status == S.TAILORING_QUEUED)
                        & (Application.updated_at < cutoff)
                    )
                )
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    for app in stuck:
        if app.status == S.TAILORING:
            transition(db, app, S.TAILORING_QUEUED, "tailoring.requeued", actor="system")
        else:
            app.updated_at = utcnow()
    await db.commit()
    return [a.id for a in stuck]
