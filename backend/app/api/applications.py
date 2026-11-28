import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy import select

from app.api.deps import AppSettings, CurrentUser, DbSession, RedisClient
from app.api.resumes import resume_out
from app.database import get_sessionmaker
from app.models import Application, BrowserSession, Job, JobEvent, Resume, User
from app.models.resume import ApprovalStatus
from app.schemas.application import (
    ApplicationJob,
    ApplicationOut,
    ApplicationSummaryOut,
    ApproveResumeIn,
    AttentionOut,
    BrowserSessionOut,
    CoverLetterIn,
    CoverLetterOut,
    HandBackIn,
    JobEventOut,
    LiveViewOut,
    StartApplicationIn,
    TailorIn,
)
from app.services import attention, tailoring
from app.services.application_service import (
    ApplicationError,
    ApplicationNotFound,
    ApplicationService,
)
from app.services.browser.provider import BrowserProvider, get_browser_provider
from app.services.browser.session_service import BrowserSessionService
from app.services.cover_letter_service import CoverLetterService
from app.services.discovery_service import DiscoveryService, JobNotVisible
from app.services.llm_service import LLMService, LLMTask
from app.utils.pdf import cover_letter_pdf, resume_pdf, safe_filename

router = APIRouter(prefix="/applications", tags=["applications"])


def get_service(db: DbSession, settings: AppSettings) -> ApplicationService:
    return ApplicationService(db, settings)


Service = Annotated[ApplicationService, Depends(get_service)]


def get_browser_service(
    db: DbSession,
    settings: AppSettings,
    redis: RedisClient,
    provider: Annotated[BrowserProvider | None, Depends(get_browser_provider)],
) -> BrowserSessionService:
    return BrowserSessionService(db, settings, provider, redis)


Browser = Annotated[BrowserSessionService, Depends(get_browser_service)]
# Server-sent events: how often new events are checked for, and when the stream is closed
# (the browser's EventSource reconnects with Last-Event-ID, so nothing is missed).
STREAM_POLL_S = 1.0
STREAM_MAX_S = 300.0
STREAM_HEARTBEAT_S = 15.0


def _error(err: ApplicationError) -> JSONResponse:
    return JSONResponse({"detail": str(err), "code": err.code}, status_code=err.status)


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found")


def _summary(
    app: Application,
    job: Job,
    session: BrowserSession | None = None,
    *,
    description: bool = False,
) -> dict:  # type: ignore[type-arg]
    action = attention.action_required(app, session)
    return {
        "action_required": action.value if action else None,
        "id": app.id,
        "status": app.status,
        "job": ApplicationJob(
            id=job.id,
            title=job.title,
            company=job.company,
            location=job.location,
            job_url=job.job_url,
            description=job.description if description else None,
        ),
        "error": app.error,
        "selected_at": app.selected_at,
        "resume_approved_at": app.resume_approved_at,
        "submitted_at": app.submitted_at,
        "submitted_by": app.submitted_by,
        "cancelled_at": app.cancelled_at,
        "cancel_reason": app.cancel_reason,
        "created_at": app.created_at,
        "updated_at": app.updated_at,
    }


async def _browser_out(
    browser: BrowserSessionService, s: BrowserSession | None
) -> BrowserSessionOut | None:
    if s is None:
        return None
    report = s.report or {}
    return BrowserSessionOut(
        id=s.id,
        status=s.status,
        control=s.control,
        outcome=s.outcome,
        message=report.get("message"),
        confirmation=report.get("confirmation"),
        filled_fields=report.get("filled_fields") or [],
        unanswered_questions=report.get("unanswered_questions") or [],
        error=s.error,
        run_count=s.run_count,
        cost_usd=round(
            float(s.agent_cost_usd) + float(s.browser_cost_usd) + float(s.proxy_cost_usd), 4
        ),
        agent_cost_usd=float(s.agent_cost_usd or 0),
        browser_cost_usd=float(s.browser_cost_usd or 0),
        proxy_cost_usd=float(s.proxy_cost_usd or 0),
        live_view_available=await browser.has_live_view(s),
        files=[
            {"kind": f.get("kind", ""), "name": str(f.get("path") or f.get("name")).split("/")[-1]}
            for f in s.uploaded_files or []
        ],
        live_until=s.live_until,
        created_at=s.created_at,
        ended_at=s.ended_at,
        end_reason=s.end_reason,
    )


async def _detail(
    svc: ApplicationService, user_id: uuid.UUID, app_id: uuid.UUID, browser: BrowserSessionService
) -> ApplicationOut:
    v = await svc.view(user_id, app_id)
    tailored = resume_out(v.tailored) if v.tailored else None
    session = await browser.latest(app_id)
    app = v.application
    user = await svc.db.get(User, user_id)
    cover_letter = (
        CoverLetterOut(
            status=app.cover_letter_status,
            text=app.cover_letter,
            error=app.cover_letter_error,
            approved_at=app.cover_letter_approved_at,
        )
        if app.cover_letter_status
        else None
    )
    return ApplicationOut.model_validate(
        {
            **_summary(v.application, v.job, session, description=True),
            "master_resume_id": v.application.master_resume_id,
            "tailored_resume": tailored,
            "master_content": v.master.structured_content if v.master else None,
            "master_label": v.master.label if v.master else None,
            "ai_tailoring_enabled": LLMService(svc.settings, svc.db).is_enabled(
                LLMTask.RESUME_TAILORING
            ),
            "approval_needs_acknowledgment": bool(
                v.tailored
                and v.tailored.approval_status == ApprovalStatus.DRAFT
                and tailoring.needs_acknowledgment(v.tailored.extraction_warnings)
            ),
            "browser_automation_enabled": browser.provider is not None,
            "browser": await _browser_out(browser, session),
            "cover_letter": cover_letter,
            "ai_cover_letters_enabled": LLMService(svc.settings, svc.db).is_enabled(
                LLMTask.COVER_LETTER
            ),
            "review_cover_letters": bool(user is None or user.review_cover_letters),
            "fill_cover_letters": bool(user is None or user.fill_cover_letters),
            "auto_submit_applications": bool(user and user.auto_submit_applications),
        }
    )


@router.get("", response_model=list[ApplicationSummaryOut])
async def list_applications(user: CurrentUser, svc: Service) -> list[ApplicationSummaryOut]:
    rows = await svc.list_for_user(user.id)
    sessions = await attention.open_sessions(svc.db, user.id, [a.id for a, _ in rows])
    return [
        ApplicationSummaryOut.model_validate(_summary(a, j, sessions.get(a.id))) for a, j in rows
    ]


@router.get("/attention", response_model=list[AttentionOut])
async def needs_attention(user: CurrentUser, db: DbSession) -> list[AttentionOut]:
    """Applications waiting for the user (polled by the site for notifications)."""
    return [AttentionOut(**vars(a)) for a in await attention.for_user(db, user.id)]


@router.post("", response_model=ApplicationOut, status_code=status.HTTP_201_CREATED)
async def start_application(
    body: StartApplicationIn, user: CurrentUser, svc: Service, db: DbSession, browser: Browser
) -> ApplicationOut | JSONResponse:
    """Start again for a selected job (e.g. after cancelling, or after a profile change)."""
    try:
        await DiscoveryService(db).get(user.id, body.job_id)
        app = await svc.start(user.id, body.job_id)
        await db.commit()
    except JobNotVisible:
        raise HTTPException(status_code=404, detail="Job not found") from None
    except ApplicationNotFound:
        raise HTTPException(status_code=404, detail="Job not found") from None
    except ApplicationError as err:
        await db.rollback()
        return _error(err)
    return await _detail(svc, user.id, app.id, browser)


@router.get("/{app_id}", response_model=ApplicationOut)
async def get_application(
    app_id: uuid.UUID, user: CurrentUser, svc: Service, browser: Browser
) -> ApplicationOut:
    try:
        return await _detail(svc, user.id, app_id, browser)
    except ApplicationNotFound:
        raise _not_found() from None


@router.get("/{app_id}/events", response_model=list[JobEventOut])
async def list_events(
    app_id: uuid.UUID,
    user: CurrentUser,
    svc: Service,
    after: Annotated[int, Query(ge=0)] = 0,
) -> list[JobEventOut]:
    try:
        return [JobEventOut.model_validate(e) for e in await svc.events(user.id, app_id, after)]
    except ApplicationNotFound:
        raise _not_found() from None


async def _act(
    svc: ApplicationService,
    browser: BrowserSessionService,
    user_id: uuid.UUID,
    app_id: uuid.UUID,
    coro,  # type: ignore[no-untyped-def]
) -> ApplicationOut | JSONResponse:
    try:
        await coro
    except ApplicationNotFound:
        raise _not_found() from None
    except ApplicationError as err:
        await svc.db.rollback()
        return _error(err)
    return await _detail(svc, user_id, app_id, browser)


@router.post("/{app_id}/tailor", response_model=ApplicationOut)
async def tailor(
    app_id: uuid.UUID, body: TailorIn, user: CurrentUser, svc: Service, browser: Browser
) -> ApplicationOut | JSONResponse:
    """Regenerate the tailored resume with AI, or start from your resume and tailor it yourself."""
    return await _act(svc, browser, user.id, app_id, svc.tailor(user.id, app_id, mode=body.mode))


@router.post("/{app_id}/resume/approve", response_model=ApplicationOut)
async def approve_resume(
    app_id: uuid.UUID, body: ApproveResumeIn, user: CurrentUser, svc: Service, browser: Browser
) -> ApplicationOut | JSONResponse:
    return await _act(
        svc,
        browser,
        user.id,
        app_id,
        svc.approve_resume(user.id, app_id, acknowledge_warnings=body.acknowledge_warnings),
    )


@router.post("/{app_id}/resume/new-version", response_model=ApplicationOut)
async def new_resume_version(
    app_id: uuid.UUID, user: CurrentUser, svc: Service, browser: Browser
) -> ApplicationOut | JSONResponse:
    return await _act(svc, browser, user.id, app_id, svc.new_resume_version(user.id, app_id))


@router.post("/{app_id}/cancel", response_model=ApplicationOut)
async def cancel(
    app_id: uuid.UUID, user: CurrentUser, svc: Service, browser: Browser
) -> ApplicationOut | JSONResponse:
    return await _act(svc, browser, user.id, app_id, svc.cancel(user.id, app_id))


@router.post("/{app_id}/mark-submitted", response_model=ApplicationOut)
async def mark_submitted(
    app_id: uuid.UUID, user: CurrentUser, svc: Service, browser: Browser
) -> ApplicationOut | JSONResponse:
    """The user submitted this application themselves."""
    return await _act(svc, browser, user.id, app_id, svc.mark_submitted(user.id, app_id))


# --- Documents for the employer -----------------------------------------------------------------


def _pdf(content: bytes, filename: str) -> Response:
    return Response(
        content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/{app_id}/resume.pdf")
async def tailored_resume_pdf(app_id: uuid.UUID, user: CurrentUser, svc: Service) -> Response:
    """The tailored resume as the PDF the browser agent uploads."""
    try:
        v = await svc.view(user.id, app_id)
    except ApplicationNotFound:
        raise _not_found() from None
    if v.tailored is None:
        raise HTTPException(status_code=404, detail="No tailored resume yet")
    content = v.tailored.structured_content or {}
    return _pdf(resume_pdf(content), safe_filename(content.get("full_name"), "Resume"))


@router.get("/{app_id}/cover-letter.pdf")
async def cover_letter_file(
    app_id: uuid.UUID, user: CurrentUser, svc: Service, db: DbSession
) -> Response:
    try:
        v = await svc.view(user.id, app_id)
    except ApplicationNotFound:
        raise _not_found() from None
    if not v.application.cover_letter:
        raise HTTPException(status_code=404, detail="No cover letter yet")
    resume: Resume | None = v.tailored
    content = (resume.structured_content or {}) if resume else {}
    contact = content.get("contact") or {}
    line = " | ".join(
        str(x) for x in (contact.get("email"), contact.get("phone"), contact.get("location")) if x
    )
    name = content.get("full_name")
    return _pdf(
        cover_letter_pdf(v.application.cover_letter, name=name, contact_line=line),
        safe_filename(name, "Cover Letter"),
    )


@router.post("/{app_id}/cover-letter/approve", response_model=ApplicationOut)
async def approve_cover_letter(
    app_id: uuid.UUID,
    body: CoverLetterIn,
    user: CurrentUser,
    svc: Service,
    db: DbSession,
    browser: Browser,
) -> ApplicationOut | JSONResponse:
    """Approve the cover letter (as edited). If the AI is waiting for it, it continues."""
    return await _act(
        svc, browser, user.id, app_id, CoverLetterService(db).approve(user.id, app_id, body.text)
    )


@router.post("/{app_id}/cover-letter/regenerate", response_model=ApplicationOut)
async def regenerate_cover_letter(
    app_id: uuid.UUID, user: CurrentUser, svc: Service, db: DbSession, browser: Browser
) -> ApplicationOut | JSONResponse:
    return await _act(
        svc, browser, user.id, app_id, CoverLetterService(db).regenerate(user.id, app_id)
    )


# --- Filling in the form in a cloud browser (M5) ----------------------------------------------


@router.post("/{app_id}/browser/start", response_model=ApplicationOut)
async def start_browser(
    app_id: uuid.UUID, user: CurrentUser, svc: Service, browser: Browser
) -> ApplicationOut | JSONResponse:
    """Open a cloud browser and let the AI fill in the employer's form (it submits only if the
    user turned on automatic submission)."""
    return await _act(svc, browser, user.id, app_id, browser.start(user.id, app_id))


@router.post("/{app_id}/browser/take-control", response_model=ApplicationOut)
async def take_control(
    app_id: uuid.UUID, user: CurrentUser, svc: Service, browser: Browser
) -> ApplicationOut | JSONResponse:
    """Stop the AI and use the browser yourself in Live View."""
    return await _act(svc, browser, user.id, app_id, browser.take_control(user.id, app_id))


@router.post("/{app_id}/browser/hand-back", response_model=ApplicationOut)
async def hand_back(
    app_id: uuid.UUID, body: HandBackIn, user: CurrentUser, svc: Service, browser: Browser
) -> ApplicationOut | JSONResponse:
    """Let the AI continue from the page as it is now, optionally with a note."""
    return await _act(svc, browser, user.id, app_id, browser.hand_back(user.id, app_id, body.note))


@router.post("/{app_id}/browser/mark-filled", response_model=ApplicationOut)
async def mark_filled(
    app_id: uuid.UUID, user: CurrentUser, svc: Service, browser: Browser
) -> ApplicationOut | JSONResponse:
    return await _act(svc, browser, user.id, app_id, browser.mark_filled(user.id, app_id))


@router.post("/{app_id}/browser/stop", response_model=ApplicationOut)
async def stop_browser(
    app_id: uuid.UUID, user: CurrentUser, svc: Service, browser: Browser
) -> ApplicationOut | JSONResponse:
    return await _act(svc, browser, user.id, app_id, browser.stop(user.id, app_id))


@router.post("/{app_id}/browser/live-view", response_model=LiveViewOut)
async def live_view(
    app_id: uuid.UUID, user: CurrentUser, browser: Browser
) -> LiveViewOut | JSONResponse:
    """The Live View address, for the owner only. It is a credential: never cached or stored."""
    try:
        view = await browser.live_view(user.id, app_id)
    except ApplicationNotFound:
        raise _not_found() from None
    except ApplicationError as err:
        return _error(err)
    return JSONResponse(
        LiveViewOut(
            url=view.url, interactive=view.interactive, live_until=view.live_until
        ).model_dump(mode="json"),
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@router.get("/{app_id}/stream")
async def stream_events(
    app_id: uuid.UUID,
    request: Request,
    user: CurrentUser,
    svc: Service,
    after: Annotated[int, Query(ge=0)] = 0,
    last_event_id: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    """Server-sent events: the application's ``job_events`` as they are written."""
    try:
        await svc.events(user.id, app_id, after=2**62)  # ownership check
    except ApplicationNotFound:
        raise _not_found() from None
    await svc.db.close()  # don't hold a connection for the stream's lifetime
    cursor = max(after, int(last_event_id) if (last_event_id or "").isdigit() else 0)
    user_id = user.id

    async def events() -> AsyncIterator[str]:
        last = cursor
        started = time.monotonic()
        quiet_since = started
        yield "retry: 3000\n\n"
        while time.monotonic() - started < STREAM_MAX_S:
            if await request.is_disconnected():
                return
            async with get_sessionmaker()() as db:
                rows = list(
                    (
                        await db.execute(
                            select(JobEvent)
                            .where(
                                JobEvent.application_id == app_id,
                                JobEvent.user_id == user_id,
                                JobEvent.id > last,
                            )
                            .order_by(JobEvent.id)
                            .limit(100)
                        )
                    ).scalars()
                )
            for e in rows:
                last = e.id
                payload = JobEventOut.model_validate(e).model_dump_json()
                yield f"id: {e.id}\nevent: job_event\ndata: {payload}\n\n"
            now = time.monotonic()
            if rows:
                quiet_since = now
            elif now - quiet_since >= STREAM_HEARTBEAT_S:
                quiet_since = now
                yield ": keep-alive\n\n"
            await asyncio.sleep(STREAM_POLL_S)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
    )
