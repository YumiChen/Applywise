from typing import Any

from fastapi import APIRouter

from app.api.deps import AppSettings, CurrentUser
from app.services.llm_service import task_status

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/capabilities")
async def capabilities(_user: CurrentUser, settings: AppSettings) -> dict[str, Any]:
    """Feature availability for the UI. Never includes credentials."""
    return {
        "ai_tasks": task_status(settings),
        "max_upload_mb": settings.max_upload_mb,
        "accepted_resume_types": [".pdf", ".docx", ".txt"],
    }
