from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.api.deps import CurrentUser, DbSession
from app.schemas.job_preference import JobPreferencesIn, JobPreferencesOut
from app.services.preference_service import PreferenceError, PreferenceService

router = APIRouter(prefix="/preferences", tags=["preferences"])


def get_service(db: DbSession) -> PreferenceService:
    return PreferenceService(db)


Service = Annotated[PreferenceService, Depends(get_service)]


@router.get("", response_model=JobPreferencesOut)
async def get_preferences(user: CurrentUser, svc: Service) -> JobPreferencesOut:
    return await svc.get(user.id)


@router.put("", response_model=JobPreferencesOut)
async def put_preferences(
    body: JobPreferencesIn, user: CurrentUser, svc: Service
) -> JobPreferencesOut | JSONResponse:
    try:
        return await svc.save(user.id, body)
    except PreferenceError as err:
        return JSONResponse({"detail": str(err), "code": err.code}, status_code=err.status)
