"""Filling in an application's form in a cloud browser (milestone 5).

User actions (API): start, take control, hand back to the AI, mark as filled, stop, open Live
View. Worker side: :func:`advance_session` moves one session forward (starts the agent's run,
follows it, applies its report) and :func:`reconcile` closes expired or orphaned sessions.

Invariants:

* one open browser per application (partial unique index), and one worker at a time per
  application (Postgres advisory lock);
* the agent never acts while the user is in control: taking control cancels the run, a run
  started concurrently is cancelled as soon as it is seen, and only "hand back" starts a new one;
* the Live View URL stays in Redis (encrypted, TTL) and never reaches the DB, events or logs.
"""

import hashlib
import json
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from pydantic import ValidationError
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.logging import get_logger
from app.models import Application, AuditEvent, BrowserSession, Job, JobEvent, Resume, User
from app.models.application import ApplicationStatus
from app.models.application_answer import Sensitivity
from app.models.browser_session import BrowserControl, BrowserSessionStatus, can_change_control
from app.models.job import AvailabilityStatus
from app.models.mixins import utcnow
from app.services.answer_service import AnswerService
from app.services.application_service import (
    ApplicationError,
    ApplicationNotFound,
    add_event,
    transition,
)
from app.services.browser import instructions, live_view
from app.services.browser.provider import (
    RUN_CANCELLED,
    RUN_COMPLETED,
    TERMINAL_RUN_STATES,
    BrowserProvider,
    BrowserProviderError,
    FileToUpload,
    SessionCost,
)
from app.services.cover_letter_service import APPROVED as COVER_LETTER_APPROVED
from app.services.cover_letter_service import request_cover_letter
from app.services.profile_service import ProfileService
from app.utils.after_commit import call_after_commit
from app.utils.pdf import cover_letter_pdf, resume_pdf, safe_filename

log = get_logger(__name__)
S = ApplicationStatus
C = BrowserControl
ACTIVE = BrowserSessionStatus.ACTIVE
FILLING_STATUSES = (S.FILLING, S.FORM_FILLED)
# A session that should be followed but wasn't polled for this long lost its worker chain.
LOST_POLL_AFTER = timedelta(minutes=2)
MAX_STOP_ATTEMPTS = 10
_LOCK_NAMESPACE = 7301


def _dispatch_advance(db: AsyncSession, session_id: uuid.UUID) -> None:
    def _send() -> None:
        from app.workers import dispatch

        dispatch.advance_browser(session_id)

    call_after_commit(db, _send)


def _dispatch_stop(db: AsyncSession, session_id: uuid.UUID) -> None:
    def _send() -> None:
        from app.workers import dispatch

        dispatch.stop_browser(session_id)

    call_after_commit(db, _send)


def _event(
    db: AsyncSession, s: BrowserSession, event_type: str, actor: str, data: dict[str, Any]
) -> None:
    """History entry for a browser change that doesn't change the application's status."""
    db.add(
        JobEvent(
            user_id=s.user_id,
            application_id=s.application_id,
            event_type=event_type,
            actor=actor,
            data={"browser_session_id": str(s.id), **data},
        )
    )


def _set_control(
    db: AsyncSession,
    s: BrowserSession,
    new: BrowserControl,
    event_type: str,
    actor: str,
    data: dict[str, Any] | None = None,
) -> None:
    if s.control == new:
        return
    if not can_change_control(s.control, new):
        raise ApplicationError(
            "The browser has moved on. Refresh to see its current state.",
            code="invalid_control",
        )
    old = s.control
    s.control = new
    _event(db, s, event_type, actor, {"from_control": old, "to_control": new, **(data or {})})


def end_session(
    db: AsyncSession,
    s: BrowserSession,
    app: Application,
    *,
    reason: str,
    actor: str,
    error: str | None = None,
    move_app: bool = True,
) -> None:
    """Close the session (no commit). The provider browser is stopped after commit.

    The application returns to ``ready`` (the filled form is gone with the browser), unless
    ``move_app`` is False (the caller is cancelling it)."""
    if s.status != ACTIVE:
        return
    s.status = BrowserSessionStatus.ENDED
    s.ended_at = utcnow()
    s.end_reason = reason
    s.pending_note = None
    if error:
        s.error = error[:500]
    data = {"browser_session_id": str(s.id), "reason": reason}
    if move_app and app.status in FILLING_STATUSES:
        transition(db, app, S.READY, "browser.ended", actor=actor, data=data)
    else:
        add_event(db, app, "browser.ended", actor=actor, data=data)
    _dispatch_stop(db, s.id)


async def end_for_application(
    db: AsyncSession, app: Application, *, reason: str, actor: str
) -> None:
    """Close the application's open browser, if any (no commit). Used when it's cancelled;
    the application must already be locked."""
    s = (
        await db.execute(
            select(BrowserSession)
            .where(BrowserSession.application_id == app.id, BrowserSession.status == ACTIVE)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if s is not None:
        end_session(db, s, app, reason=reason, actor=actor, move_app=False)


def _hand_back_for_cover_letter(db: AsyncSession, s: BrowserSession, actor: str) -> None:
    _set_control(db, s, C.RESUMING, "browser.handed_back", actor, {"cover_letter": True})
    s.pending_note = None
    s.error = None


async def continue_after_cover_letter(db: AsyncSession, app: Application, *, actor: str) -> None:
    """A cover letter was approved: if the agent stopped for it, hand back (no commit).
    The application must already be locked."""
    s = (
        await db.execute(
            select(BrowserSession)
            .where(BrowserSession.application_id == app.id, BrowserSession.status == ACTIVE)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if s is None or s.control != C.WAITING or s.outcome != "needs_cover_letter":
        return
    _hand_back_for_cover_letter(db, s, actor)
    _dispatch_advance(db, s.id)


async def close_for_closed_job(
    db: AsyncSession, s: BrowserSession, app: Application, *, actor: str
) -> None:
    """The posting no longer takes applications: mark the job closed, close the browser and the
    application (no commit). Application and session must already be locked."""
    job = await db.get(Job, app.job_id, with_for_update=True)
    if job is not None and job.availability_status not in (
        AvailabilityStatus.EXPIRED,
        AvailabilityStatus.UNAVAILABLE,
    ):
        job.availability_status = AvailabilityStatus.EXPIRED
    end_session(db, s, app, reason="job_closed", actor=actor, move_app=False)
    if app.status != S.CANCELLED:
        app.cancelled_at = utcnow()
        app.cancel_reason = "job_closed"
        transition(
            db,
            app,
            S.CANCELLED,
            "application.cancelled",
            actor=actor,
            data={"reason": "job_closed"},
        )
    db.add(
        AuditEvent(
            user_id=app.user_id,
            action="application.job_closed",
            details={"application_id": str(app.id), "job_id": str(app.job_id)},
        )
    )


async def mark_submitted(db: AsyncSession, s: BrowserSession, app: Application) -> None:
    """The agent submitted the application (no commit): record it and close the browser.
    Application and session must already be locked."""
    user = await db.get(User, s.user_id)
    allowed = bool(user and user.auto_submit_applications)
    if not allowed:
        # The agent was told not to submit. Record what happened, and make it visible.
        log.warning("browser_unexpected_submission", browser_session_id=str(s.id))
    data = {"browser_session_id": str(s.id), "auto_submit_enabled": allowed}
    if app.status in FILLING_STATUSES:
        app.submitted_at = utcnow()
        app.submitted_by = "ai"
        transition(db, app, S.SUBMITTED, "application.submitted", actor="ai", data=data)
    end_session(db, s, app, reason="submitted", actor="ai", move_app=False)
    db.add(
        AuditEvent(
            user_id=app.user_id,
            action="application.submitted",
            details={"application_id": str(app.id), "by": "ai", **data},
        )
    )


@dataclass
class LiveView:
    url: str
    interactive: bool
    live_until: datetime | None


class BrowserSessionService:
    def __init__(
        self,
        db: AsyncSession,
        settings: Settings,
        provider: BrowserProvider | None,
        redis: Redis,
    ) -> None:
        self.db = db
        self.settings = settings
        self.provider = provider
        self.redis = redis

    async def _app(self, user_id: uuid.UUID, app_id: uuid.UUID) -> Application:
        app = (
            await self.db.execute(
                select(Application)
                .where(Application.id == app_id, Application.user_id == user_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if app is None:
            raise ApplicationNotFound
        return app

    async def _active(self, app: Application) -> BrowserSession:
        s = (
            await self.db.execute(
                select(BrowserSession)
                .where(BrowserSession.application_id == app.id, BrowserSession.status == ACTIVE)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if s is None:
            raise ApplicationError(
                "There's no open browser for this application.", code="no_browser"
            )
        return s

    async def latest(self, app_id: uuid.UUID) -> BrowserSession | None:
        return (
            await self.db.execute(
                select(BrowserSession)
                .where(BrowserSession.application_id == app_id)
                .order_by(BrowserSession.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    async def has_live_view(self, s: BrowserSession) -> bool:
        return s.status == ACTIVE and await live_view.exists(self.redis, s.id)

    async def start(self, user_id: uuid.UUID, app_id: uuid.UUID) -> BrowserSession:
        if self.provider is None:
            raise ApplicationError(
                "Browser automation isn't configured on this server. Apply on the employer's "
                "site yourself.",
                code="browser_disabled",
            )
        app = await self._app(user_id, app_id)
        if app.status != S.READY:
            raise ApplicationError(
                "Approve the tailored resume before filling in the application.",
                code="invalid_state",
            )
        job = await self.db.get(Job, app.job_id)
        if job is None or not job.job_url:
            raise ApplicationError(
                "This listing has no link to the employer's site.", code="no_job_url"
            )
        s = BrowserSession(
            user_id=user_id,
            application_id=app.id,
            provider=self.provider.name,
            status=ACTIVE,
            control=C.RESUMING,
            report={},
            agent_cost_usd=0,
            browser_cost_usd=0,
            proxy_cost_usd=0,
            events_after=0,
            run_count=0,
            stop_attempts=0,
        )
        self.db.add(s)
        try:
            await self.db.flush()
        except IntegrityError:
            await self.db.rollback()
            raise ApplicationError(
                "A browser is already open for this application.", code="browser_open"
            ) from None
        app.error = None
        transition(
            self.db,
            app,
            S.FILLING,
            "browser.started",
            actor="user",
            data={"browser_session_id": str(s.id)},
        )
        self.db.add(
            AuditEvent(
                user_id=user_id,
                action="application.browser_started",
                details={"application_id": str(app.id), "browser_session_id": str(s.id)},
            )
        )
        _dispatch_advance(self.db, s.id)
        await self.db.commit()
        return s

    async def take_control(self, user_id: uuid.UUID, app_id: uuid.UUID) -> BrowserSession:
        app = await self._app(user_id, app_id)
        s = await self._active(app)
        run_id = s.current_run_id
        _set_control(self.db, s, C.USER, "browser.user_took_control", "user")
        # The agent's run (if any) is cancelled now; the browser stays open for keep-alive.
        s.live_until = utcnow() + timedelta(seconds=self.settings.browser_use_keep_alive_seconds)
        if run_id:
            _dispatch_advance(self.db, s.id)  # follows the run until it has stopped
        await self.db.commit()
        if run_id and self.provider is not None:
            try:
                await self.provider.cancel_run(run_id)
            except BrowserProviderError:
                log.warning("browser_cancel_deferred", browser_session_id=str(s.id))
        return s

    async def hand_back(
        self, user_id: uuid.UUID, app_id: uuid.UUID, note: str | None
    ) -> BrowserSession:
        if self.provider is None:
            raise ApplicationError(
                "Browser automation isn't configured on this server.", code="browser_disabled"
            )
        app = await self._app(user_id, app_id)
        s = await self._active(app)
        note = (note or "").strip()[:1000] or None
        _set_control(
            self.db, s, C.RESUMING, "browser.handed_back", "user", {"with_note": bool(note)}
        )
        s.pending_note = note
        s.error = None
        if app.status == S.FORM_FILLED:
            transition(self.db, app, S.FILLING, "browser.resumed", actor="user")
        _dispatch_advance(self.db, s.id)
        await self.db.commit()
        return s

    async def mark_filled(self, user_id: uuid.UUID, app_id: uuid.UUID) -> BrowserSession:
        app = await self._app(user_id, app_id)
        s = await self._active(app)
        if app.status != S.FILLING or s.control not in (C.USER, C.WAITING):
            raise ApplicationError(
                "Take control (or wait for the AI to stop) before marking the form as filled.",
                code="invalid_control",
            )
        transition(
            self.db,
            app,
            S.FORM_FILLED,
            "browser.marked_filled",
            actor="user",
            data={"browser_session_id": str(s.id)},
        )
        await self.db.commit()
        return s

    async def stop(self, user_id: uuid.UUID, app_id: uuid.UUID) -> BrowserSession:
        app = await self._app(user_id, app_id)
        s = await self._active(app)
        end_session(self.db, s, app, reason="stopped_by_user", actor="user")
        await self.db.commit()
        return s

    async def live_view(self, user_id: uuid.UUID, app_id: uuid.UUID) -> LiveView:
        app = await self._app(user_id, app_id)
        s = await self._active(app)
        view_id, interactive, live_until = s.id, s.control == C.USER, s.live_until
        idle_browser = s.provider_browser_id if _idle(s) else None
        await self.db.rollback()  # release the row locks; nothing was changed
        url = await live_view.get(self.redis, view_id)
        if not url:
            raise ApplicationError(
                "The browser isn't ready to view yet.", code="no_live_view", status=404
            )
        # The provider may have closed an idle browser: its Live View would wait forever.
        if idle_browser and self.provider is not None:
            if await self.provider.browser_alive(idle_browser) is False:
                app = await self._app(user_id, app_id)
                s = await self._active(app)
                end_session(
                    self.db, s, app, reason="browser_stopped", actor="system",
                    error=BROWSER_STOPPED_ERROR,
                )  # fmt: skip
                await self.db.commit()
                await live_view.forget(self.redis, view_id)
                raise ApplicationError(BROWSER_STOPPED_ERROR, code="browser_stopped", status=410)
        log.info("browser_live_view_opened", browser_session_id=str(view_id))
        return LiveView(url=url, interactive=interactive, live_until=live_until)


# --- Worker side ------------------------------------------------------------------------------


@asynccontextmanager
async def application_lock(db: AsyncSession, application_id: uuid.UUID) -> AsyncIterator[bool]:
    """Session-level advisory lock on its own connection, so commits in between don't drop it."""
    engine = db.bind
    async with engine.connect() as conn:
        args = (_LOCK_NAMESPACE, func.hashtext(str(application_id)))
        got = bool(await conn.scalar(select(func.pg_try_advisory_lock(*args))))
        try:
            yield got
        finally:
            if got:
                await conn.scalar(select(func.pg_advisory_unlock(*args)))


async def _locked_session(db: AsyncSession, session_id: uuid.UUID) -> BrowserSession:
    return (
        await db.execute(
            select(BrowserSession)
            .where(BrowserSession.id == session_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _locked_app(db: AsyncSession, app_id: uuid.UUID) -> Application:
    return (
        await db.execute(
            select(Application)
            .where(Application.id == app_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


@dataclass
class _RunInputs:
    app: Application
    job: Job
    resume: Resume
    cover_letter: str | None
    agent: instructions.AgentSettings


async def _run_inputs(db: AsyncSession, s: BrowserSession) -> _RunInputs | None:
    app = await db.get(Application, s.application_id)
    job = await db.get(Job, app.job_id) if app else None
    resume = (
        await db.get(Resume, app.tailored_resume_id) if app and app.tailored_resume_id else None
    )
    if app is None or job is None or resume is None or not job.job_url:
        return None
    approved = app.cover_letter_status == COVER_LETTER_APPROVED and app.cover_letter
    user = await db.get(User, s.user_id)
    return _RunInputs(
        app,
        job,
        resume,
        app.cover_letter if approved else None,
        agent=instructions.AgentSettings(
            accept_consents=bool(user and user.accept_application_consents),
            fill_cover_letters=bool(user is None or user.fill_cover_letters),
            auto_submit=bool(user and user.auto_submit_applications),
        ),
    )


async def _first_task(
    db: AsyncSession, s: BrowserSession, inputs: _RunInputs, files: list[dict[str, str]]
) -> str:
    profile = (await ProfileService(db).get(s.user_id)).model_dump()
    answers = [
        {"question": a.question, "answer": a.answer}
        for a in await AnswerService(db).list_for_user(s.user_id)
        # Protected self-identification answers are never sent to the browser agent.
        if a.sensitivity != Sensitivity.PROTECTED and a.answer_state == "answered" and a.answer
    ]
    content = inputs.resume.structured_content or {}
    data = instructions.candidate_data(profile=profile, resume=content, answers=answers)
    return instructions.first_run_task(
        inputs.job,
        data,
        content,
        files=files,
        cover_letter=inputs.cover_letter,
        settings=inputs.agent,
    )


def _digest(value: object) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def _wanted_documents(inputs: _RunInputs) -> list[tuple[str, str, str, object]]:
    """(kind, file name, digest of the source, render) for the files the agent should have."""
    content = inputs.resume.structured_content or {}
    name = content.get("full_name")
    out: list[tuple[str, str, str, object]] = [
        ("resume", safe_filename(name, "Resume"), _digest(content), lambda: resume_pdf(content))
    ]
    if inputs.cover_letter:
        letter = inputs.cover_letter
        contact = content.get("contact") or {}
        line = " | ".join(
            str(v)
            for v in (contact.get("email"), contact.get("phone"), contact.get("location"))
            if v
        )
        out.append(
            (
                "cover_letter",
                safe_filename(name, "Cover Letter"),
                _digest(letter),
                lambda: cover_letter_pdf(letter, name=name, contact_line=line),
            )
        )
    return out


async def _upload_documents(
    provider: BrowserProvider, s: BrowserSession, inputs: _RunInputs
) -> tuple[str | None, list[dict[str, str]]]:
    """Upload the resume (and approved cover letter) PDFs the agent doesn't have yet.

    Best effort: if anything fails the agent runs without them and reports requested uploads.
    Returns the workspace id and the session's files (to record on the session)."""
    have = {f["kind"]: f for f in (s.uploaded_files or []) if f.get("kind")}
    workspace_id = s.provider_workspace_id
    todo: list[tuple[str, str, FileToUpload]] = []
    for kind, name, digest, render in _wanted_documents(inputs):
        if have.get(kind, {}).get("digest") == digest:
            continue
        try:
            content = render()  # type: ignore[operator]
        except Exception:  # noqa: BLE001 - a rendering bug must not stop the agent
            log.exception("browser_document_render_failed", kind=kind)
            continue
        todo.append((kind, digest, FileToUpload(name=name, content=content)))
    if not todo:
        return workspace_id, list(have.values())
    try:
        if not workspace_id:
            workspace_id = await provider.create_workspace()
        uploaded = await provider.upload_files(workspace_id, [f for _, _, f in todo])
    except BrowserProviderError:
        log.warning("browser_document_upload_failed", browser_session_id=str(s.id))
        return workspace_id, list(have.values())
    for (kind, digest, _), u in zip(todo, uploaded, strict=True):
        have[kind] = {"kind": kind, "name": u.name, "path": u.path, "id": u.id, "digest": digest}
    return workspace_id, list(have.values())


async def _drain_events(
    db: AsyncSession,
    settings: Settings,
    provider: BrowserProvider,
    redis: Redis,
    s: BrowserSession,
) -> None:
    ttl = settings.browser_use_keep_alive_seconds + settings.browser_run_timeout_minutes * 60
    run_id = s.current_run_id
    assert run_id
    try:
        for _ in range(10):
            page = await provider.run_events(run_id, s.events_after)
            for e in page.events:
                if e.type not in ("browser.ready", "browser.reattached"):
                    continue
                url = e.data.get("live_view_url")
                if live_view.is_safe_url(url):
                    first = not await live_view.exists(redis, s.id)
                    await live_view.store(redis, s.id, url, ttl)
                    if first:
                        _event(db, s, "browser.live_view_ready", "system", {})
                browser_id = e.data.get("browser_session_id")
                if browser_id:
                    s.provider_browser_id = str(browser_id)[:128]
            s.events_after = page.next_after
            if not page.has_more:
                break
    except BrowserProviderError:
        log.warning("browser_events_unavailable", browser_session_id=str(s.id))


async def _session_cost(provider: BrowserProvider, session_id: str | None) -> SessionCost | None:
    """Best effort: a missing cost never blocks the workflow."""
    if not session_id:
        return None
    try:
        return await provider.session_cost(session_id)
    except BrowserProviderError:
        return None


def _apply_cost(s: BrowserSession, cost: SessionCost | None) -> None:
    if cost is not None:
        s.browser_cost_usd = cost.browser_usd
        s.proxy_cost_usd = cost.proxy_usd


def _report(output: dict[str, Any] | None) -> instructions.AgentReport:
    try:
        return instructions.AgentReport.model_validate(output or {})
    except ValidationError:
        return instructions.AgentReport(
            outcome="needs_user",
            message="The AI stopped without saying where it got to. Check the browser.",
        )


_COVER_LETTER_LABEL = re.compile(r"cover[\s_-]*letter|motivation(al)?\s+letter", re.I)


_SIGN_IN = re.compile(
    r"\b(sign[\s-]?(in|up)|log[\s-]?in|create (an |a new )?account|register|registration|"
    r"verification code|verify (your |the )?(email|phone))\b",
    re.I,
)


def _asks_sign_in(report: instructions.AgentReport) -> bool:
    """The agent stopped for a sign-in or account wall but reported it as "needs_user"."""
    return bool(_SIGN_IN.search(report.message)) or any(
        _SIGN_IN.search(q.label) for q in report.unanswered_questions if q.required
    )


def _left_cover_letter(report: instructions.AgentReport) -> bool:
    """The agent left a cover letter field unanswered (it sometimes does, instead of asking)."""
    return any(_COVER_LETTER_LABEL.search(q.label) for q in report.unanswered_questions)


def _apply_result(
    db: AsyncSession,
    settings: Settings,
    s: BrowserSession,
    app: Application,
    status: str,
    output: dict[str, Any] | None,
    *,
    wants_cover_letter: bool = False,
) -> None:
    """The agent's run ended while it was in control: record what it did, then wait.

    ``wants_cover_letter``: the user fills cover letters and none is approved yet. A run that
    stops with a cover letter field unanswered is then treated as asking for one."""
    if status == RUN_COMPLETED:
        report = _report(output)
        if (
            wants_cover_letter
            and report.outcome in ("needs_user", "form_filled")
            and _left_cover_letter(report)
        ):
            report.outcome = "needs_cover_letter"
        elif report.outcome == "needs_user" and _asks_sign_in(report):
            report.outcome = "needs_sign_in"
        s.outcome = report.outcome
        s.report = {
            "message": report.message[:1000],
            "filled_fields": [f[:200] for f in report.filled_fields[:100]],
            "unanswered_questions": [q.model_dump() for q in report.unanswered_questions[:100]],
            "confirmation": (report.confirmation or "")[:1000] or None,
        }
        s.error = None
        data = {
            "outcome": report.outcome,
            "filled": len(report.filled_fields),
            "unanswered": len(report.unanswered_questions),
        }
        _set_control(db, s, C.WAITING, "browser.agent_stopped", "ai", data)
        if report.outcome == "form_filled" and app.status == S.FILLING:
            transition(
                db,
                app,
                S.FORM_FILLED,
                "browser.form_filled",
                actor="ai",
                data={"browser_session_id": str(s.id)},
            )
        return
    timed_out = bool(
        s.run_started_at
        and utcnow() - s.run_started_at > timedelta(minutes=settings.browser_run_timeout_minutes)
    )
    if timed_out:
        s.error = "The AI took too long and was stopped. Take over, or hand back to try again."
    elif status == RUN_CANCELLED:
        s.error = "The AI's run was stopped. Take over, or hand back to try again."
    else:
        s.error = "The AI couldn't finish. Take over in the browser, or hand back to try again."
    s.outcome = None
    _set_control(
        db,
        s,
        C.WAITING,
        "browser.agent_failed",
        "ai",
        {"run_status": status, "timed_out": timed_out},
    )


async def advance_session(
    db: AsyncSession,
    settings: Settings,
    provider: BrowserProvider,
    redis: Redis,
    session_id: uuid.UUID,
) -> bool:
    """Move one session forward. Returns True while it should be checked again soon."""
    s = await db.get(BrowserSession, session_id)
    if s is None or s.status != ACTIVE:
        return False
    app_id = s.application_id
    await db.rollback()
    async with application_lock(db, app_id) as got:
        if not got:
            return False  # another worker is on it and will reschedule itself
        return await _advance_locked(db, settings, provider, redis, session_id)


async def _advance_locked(
    db: AsyncSession,
    settings: Settings,
    provider: BrowserProvider,
    redis: Redis,
    session_id: uuid.UUID,
) -> bool:
    s = (
        await db.execute(
            select(BrowserSession)
            .where(BrowserSession.id == session_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if s.status != ACTIVE:
        return False
    now = utcnow()
    keep_alive = timedelta(seconds=settings.browser_use_keep_alive_seconds)

    # 1. Follow the recorded run (the agent's, or one being cancelled).
    if s.current_run_id:
        run_id = s.current_run_id
        await _drain_events(db, settings, provider, redis, s)
        s.last_polled_at = now
        try:
            status = await provider.run_status(run_id)
            if status not in TERMINAL_RUN_STATES:
                too_long = s.run_started_at and now - s.run_started_at > timedelta(
                    minutes=settings.browser_run_timeout_minutes
                )
                if s.control != C.AI or too_long:
                    await provider.cancel_run(run_id)
                await db.commit()
                return True
            result = await provider.get_run(run_id)
            cost = await _session_cost(provider, s.provider_session_id)
        except BrowserProviderError:
            await db.commit()
            return True
        # Keep what the events told us (the browser id): the re-lock below reloads the row,
        # and this session doesn't autoflush.
        await db.flush()
        app = await _locked_app(db, s.application_id)
        s = await _locked_session(db, session_id)
        s.agent_cost_usd = float(s.agent_cost_usd or 0) + result.cost_usd
        _apply_cost(s, cost)
        s.current_run_id = None
        s.events_after = 0
        s.live_until = now + keep_alive
        await live_view.extend(redis, s.id, s.live_until, now)
        if s.status != ACTIVE:
            await db.commit()
            return False
        if s.control == C.AI:
            user = await db.get(User, s.user_id)
            _apply_result(
                db,
                settings,
                s,
                app,
                result.status,
                result.output,
                wants_cover_letter=bool(user and user.fill_cover_letters)
                and app.cover_letter_status != COVER_LETTER_APPROVED,
            )
            if s.outcome == "job_closed":
                await close_for_closed_job(db, s, app, actor="ai")
                await db.commit()
                return False
            if s.outcome == "submitted":
                await mark_submitted(db, s, app)
                await db.commit()
                return False
            if s.outcome == "needs_cover_letter":
                if user is not None and not user.fill_cover_letters:
                    # Turned off since the run started: the user deals with the field.
                    s.outcome = "needs_user"
                elif request_cover_letter(db, app):
                    _hand_back_for_cover_letter(db, s, "system")  # one was approved earlier
        await db.commit()
        if s.control != C.RESUMING:
            return False

    # 2. The AI has been asked to act: start its run.
    if s.control != C.RESUMING:
        await db.commit()
        return False
    inputs = await _run_inputs(db, s)
    if inputs is None:
        app = await _locked_app(db, s.application_id)
        s = await _locked_session(db, session_id)
        end_session(
            db,
            s,
            app,
            reason="missing_data",
            actor="system",
            error="The job or tailored resume for this application no longer exists.",
        )
        await db.commit()
        return False
    note = s.pending_note
    workspace_id, files = await _upload_documents(provider, s, inputs)
    if workspace_id != s.provider_workspace_id or files != (s.uploaded_files or []):
        # Recorded before the run starts, so the files are deleted even if it never does.
        await _locked_app(db, s.application_id)
        s = await _locked_session(db, session_id)
        s.provider_workspace_id = workspace_id
        s.uploaded_files = files
        await db.commit()
    shown = [{k: f[k] for k in ("kind", "name", "path")} for f in files]
    task = (
        await _first_task(db, s, inputs, shown)
        if s.run_count == 0
        else instructions.follow_up_task(
            note,
            files=shown,
            cover_letter=inputs.cover_letter,
            settings=inputs.agent,
        )
    )
    try:
        started = await provider.create_run(
            task=task,
            session_id=s.provider_session_id,
            output_schema=instructions.output_schema(),
            keep_alive_s=settings.browser_use_keep_alive_seconds,
            max_cost_usd=settings.browser_use_max_cost_usd,
            workspace_id=workspace_id,
            attached_file_ids=[f["id"] for f in files if f.get("id")],
        )
    except BrowserProviderError as exc:
        app = await _locked_app(db, s.application_id)
        s = await _locked_session(db, session_id)
        s.last_polled_at = now
        if exc.retryable:
            s.error = str(exc)[:500]
            await db.commit()
            return True
        if s.run_count == 0:
            end_session(db, s, app, reason="start_failed", actor="system", error=str(exc))
        elif s.control == C.RESUMING:
            s.error = str(exc)[:500]
            _set_control(
                db, s, C.WAITING, "browser.agent_failed", "system", {"run_status": "not_started"}
            )
        await db.commit()
        return False

    await _locked_app(db, s.application_id)
    s = await _locked_session(db, session_id)
    if s.status != ACTIVE:
        # Stopped while the run was being created (the stop may have found no provider ids).
        await db.commit()
        try:
            await provider.end_session(started.session_id, None)
        except BrowserProviderError:
            log.warning("browser_orphan_run", browser_session_id=str(s.id))
        return False
    s.provider_session_id = started.session_id[:128]
    s.current_run_id = started.run_id[:128]
    s.run_started_at = now
    s.events_after = 0
    s.last_polled_at = now
    s.run_count += 1
    if s.control == C.RESUMING:
        s.pending_note = None
        s.error = None
        s.outcome = None
        _set_control(db, s, C.AI, "browser.agent_started", "ai", {"run": s.run_count})
    # Otherwise the user took over meanwhile: the next check cancels this run.
    await db.commit()
    return True


async def stop_at_provider(
    db: AsyncSession, provider: BrowserProvider | None, redis: Redis, session_id: uuid.UUID
) -> bool:
    """Close an ended session's browser at the provider. Returns True when done."""
    s = await db.get(BrowserSession, session_id)
    if s is None or s.status == ACTIVE or s.provider_stopped_at is not None:
        return True
    await live_view.forget(redis, s.id)
    s = await _locked_session(db, session_id)
    if provider is not None and (s.provider_session_id or s.provider_workspace_id):
        try:
            if s.provider_session_id:
                await provider.end_session(s.provider_session_id, s.provider_browser_id)
                # Final browser/proxy cost, now that the browser is closed.
                _apply_cost(s, await _session_cost(provider, s.provider_session_id))
            if s.provider_workspace_id:
                # The uploaded resume / cover letter hold personal data: delete them.
                await provider.delete_workspace(
                    s.provider_workspace_id, [f["path"] for f in s.uploaded_files or []]
                )
        except BrowserProviderError:
            s.stop_attempts += 1
            await db.commit()
            return False
    s.provider_stopped_at = utcnow()
    s.current_run_id = None
    await db.commit()
    return True


@dataclass
class ReconcileResult:
    ended: list[uuid.UUID]
    to_advance: list[uuid.UUID]
    to_stop: list[uuid.UUID]


BROWSER_STOPPED_ERROR = (
    "Browser Use closed the browser. It stops idle browsers after a few minutes (the keep-alive "
    "setting is ignored on its free plan) and stops all browsers when the account runs out of "
    "credits. Start again to open a new one."
)


def _idle(s: BrowserSession) -> bool:
    """Waiting for the user (no AI run): the only time the provider may close the browser."""
    return s.control in (C.WAITING, C.USER) and not s.current_run_id


async def reconcile(
    db: AsyncSession, settings: Settings, provider: BrowserProvider | None = None
) -> ReconcileResult:
    """Close expired/orphaned sessions (and ones whose browser the provider closed), and find
    sessions whose worker chain was lost."""
    now = utcnow()
    out = ReconcileResult([], [], [])
    rows = (
        await db.execute(
            select(BrowserSession, Application)
            .join(Application, Application.id == BrowserSession.application_id)
            .where(BrowserSession.status == ACTIVE)
        )
    ).all()
    for s, app in rows:
        reason = None
        if app.status not in FILLING_STATUSES:
            reason = "application_closed"
        elif now - s.created_at > timedelta(minutes=settings.browser_session_max_minutes):
            reason = "time_limit"
        elif _idle(s) and s.live_until is not None and s.live_until < now:
            reason = "expired"
        elif (
            provider is not None
            and _idle(s)
            and s.provider_browser_id
            and await provider.browser_alive(s.provider_browser_id) is False
        ):
            reason = "browser_stopped"
        if reason:
            app = await _locked_app(db, app.id)
            s = await _locked_session(db, s.id)
            if s.status == ACTIVE and (reason != "browser_stopped" or _idle(s)):
                end_session(
                    db, s, app, reason=reason, actor="system",
                    error=BROWSER_STOPPED_ERROR if reason == "browser_stopped" else None,
                )  # fmt: skip
                out.ended.append(s.id)
            continue
        followed = s.control in (C.AI, C.RESUMING) or s.current_run_id
        if followed and (s.last_polled_at or s.created_at) < now - LOST_POLL_AFTER:
            out.to_advance.append(s.id)
    out.to_stop = list(
        (
            await db.execute(
                select(BrowserSession.id).where(
                    BrowserSession.status == BrowserSessionStatus.ENDED,
                    BrowserSession.provider_stopped_at.is_(None),
                    BrowserSession.stop_attempts < MAX_STOP_ATTEMPTS,
                )
            )
        ).scalars()
    )
    await db.commit()
    return out
