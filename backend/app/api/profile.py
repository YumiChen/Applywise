from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import CurrentUser, DbSession
from app.schemas.profile import ProfileIn, ProfileOut
from app.services.profile_service import ProfileService

router = APIRouter(prefix="/profile", tags=["profile"])


def get_profile_service(db: DbSession) -> ProfileService:
    return ProfileService(db)


Service = Annotated[ProfileService, Depends(get_profile_service)]


@router.get("", response_model=ProfileOut)
async def get_profile(user: CurrentUser, svc: Service) -> ProfileOut:
    return await svc.get(user.id)


@router.put("", response_model=ProfileOut)
async def put_profile(body: ProfileIn, user: CurrentUser, svc: Service) -> ProfileOut:
    return await svc.upsert(user.id, body)
