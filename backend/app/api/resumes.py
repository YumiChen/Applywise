import json
import uuid
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from fastapi.responses import JSONResponse

from app.api.deps import AppSettings, CurrentUser, DbSession
from app.models import Resume
from app.schemas.resume import (
    ManualResumeCreate,
    ResumeOut,
    ResumeSummaryOut,
    ResumeUpdate,
    SetActiveRequest,
)
from app.services.resume_service import ResumeError, ResumeNotFound, ResumeService
from app.utils.documents import DocumentError
from app.utils.storage import get_storage

router = APIRouter(prefix="/resumes", tags=["resumes"])

# Structured content edits are bounded to keep rows reasonable.
MAX_CONTENT_BYTES = 256 * 1024


def get_resume_service(db: DbSession, settings: AppSettings) -> ResumeService:
    return ResumeService(db, settings, get_storage())


Service = Annotated[ResumeService, Depends(get_resume_service)]


def resume_error_response(err: ResumeError) -> JSONResponse:
    return JSONResponse({"detail": str(err), "code": err.code}, status_code=err.status)


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resume not found")


def resume_out(resume: Resume) -> ResumeOut:
    return ResumeOut.model_validate(
        {
            **ResumeSummaryOut.model_validate(resume).model_dump(),
            "structured_content": resume.structured_content,
            "extraction_error": resume.extraction_error,
            "extraction_warnings": resume.extraction_warnings or [],
            "generated_by": resume.generated_by,
            "has_original_file": bool(resume.storage_path),
            "extracted_text": resume.extracted_text,
        }
    )


def _enqueue_extraction(resume_id: uuid.UUID) -> None:
    from app.workers.tasks import extract_resume

    extract_resume.delay(str(resume_id))


@router.get("", response_model=list[ResumeSummaryOut])
async def list_resumes(user: CurrentUser, svc: Service) -> list[ResumeSummaryOut]:
    return [ResumeSummaryOut.model_validate(r) for r in await svc.list_for_user(user.id)]


@router.post("/upload", response_model=ResumeOut, status_code=status.HTTP_201_CREATED)
async def upload_resume(
    user: CurrentUser,
    svc: Service,
    settings: AppSettings,
    file: Annotated[UploadFile, File(description="PDF, DOCX or TXT")],
) -> ResumeOut:
    max_bytes = settings.max_upload_mb * 1024 * 1024
    data = await file.read(max_bytes + 1)
    try:
        resume, queued = await svc.create_from_upload(user.id, file.filename, data)
    except DocumentError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    if queued:
        _enqueue_extraction(resume.id)
    return resume_out(resume)


@router.post("/manual", response_model=ResumeOut, status_code=status.HTTP_201_CREATED)
async def create_manual(body: ManualResumeCreate, user: CurrentUser, svc: Service) -> ResumeOut:
    _check_size(body.structured_content.model_dump())
    return resume_out(await svc.create_manual(user.id, body.label, body.structured_content))


@router.get("/{resume_id}", response_model=ResumeOut)
async def get_resume(resume_id: uuid.UUID, user: CurrentUser, svc: Service) -> ResumeOut:
    try:
        return resume_out(await svc.get(user.id, resume_id))
    except ResumeNotFound:
        raise _not_found() from None


@router.patch("/{resume_id}", response_model=ResumeOut)
async def update_resume(
    resume_id: uuid.UUID, body: ResumeUpdate, user: CurrentUser, svc: Service
) -> ResumeOut | JSONResponse:
    if body.structured_content is not None:
        _check_size(body.structured_content.model_dump())
    try:
        resume = await svc.update_draft(
            user.id, resume_id, label=body.label, content=body.structured_content
        )
    except ResumeNotFound:
        raise _not_found() from None
    except ResumeError as err:
        return resume_error_response(err)
    return resume_out(resume)


@router.post("/{resume_id}/approve", response_model=ResumeOut)
async def approve_resume(
    resume_id: uuid.UUID, body: SetActiveRequest, user: CurrentUser, svc: Service
) -> ResumeOut | JSONResponse:
    try:
        resume = await svc.approve(
            user.id, resume_id, confirm_workflow_reset=body.confirm_workflow_reset
        )
    except ResumeNotFound:
        raise _not_found() from None
    except ResumeError as err:
        return resume_error_response(err)
    return resume_out(resume)


@router.post("/{resume_id}/activate", response_model=ResumeOut)
async def activate_resume(
    resume_id: uuid.UUID, body: SetActiveRequest, user: CurrentUser, svc: Service
) -> ResumeOut | JSONResponse:
    try:
        resume = await svc.set_active(
            user.id, resume_id, confirm_workflow_reset=body.confirm_workflow_reset
        )
    except ResumeNotFound:
        raise _not_found() from None
    except ResumeError as err:
        return resume_error_response(err)
    return resume_out(resume)


@router.post("/{resume_id}/new-version", response_model=ResumeOut, status_code=201)
async def new_version(
    resume_id: uuid.UUID, user: CurrentUser, svc: Service
) -> ResumeOut | JSONResponse:
    try:
        return resume_out(await svc.create_new_version(user.id, resume_id))
    except ResumeNotFound:
        raise _not_found() from None
    except ResumeError as err:
        return resume_error_response(err)


@router.post("/{resume_id}/retry-extraction", response_model=ResumeOut)
async def retry_extraction(
    resume_id: uuid.UUID, user: CurrentUser, svc: Service
) -> ResumeOut | JSONResponse:
    try:
        resume = await svc.retry_extraction(user.id, resume_id)
    except ResumeNotFound:
        raise _not_found() from None
    except ResumeError as err:
        return resume_error_response(err)
    _enqueue_extraction(resume.id)
    return resume_out(resume)


@router.delete("/{resume_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_resume(
    resume_id: uuid.UUID, user: CurrentUser, svc: Service
) -> Response | JSONResponse:
    try:
        await svc.delete(user.id, resume_id)
    except ResumeNotFound:
        raise _not_found() from None
    except ResumeError as err:
        return resume_error_response(err)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{resume_id}/file", response_class=Response)
async def download_original(resume_id: uuid.UUID, user: CurrentUser, svc: Service) -> Response:
    try:
        resume, data = await svc.read_original(user.id, resume_id)
    except ResumeNotFound:
        raise _not_found() from None
    name = resume.filename or "resume"
    ascii_name = name.encode("ascii", "ignore").decode() or "resume"
    return Response(
        content=data,
        media_type=resume.mime_type or "application/octet-stream",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{ascii_name.replace(chr(34), "")}"; '
                f"filename*=UTF-8''{quote(name)}"
            ),
            "Cache-Control": "private, no-store",
        },
    )


def _check_size(content: dict) -> None:
    if len(json.dumps(content)) > MAX_CONTENT_BYTES:
        raise HTTPException(status_code=413, detail="Resume content is too large.")
