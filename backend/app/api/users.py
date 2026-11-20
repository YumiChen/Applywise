from fastapi import APIRouter

from app.api.deps import CurrentUser, DbSession
from app.models import AuditEvent
from app.schemas.user import UserOut, UserSettingsIn, UserSettingsOut

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)


@router.get("/me/settings", response_model=UserSettingsOut)
async def get_settings(user: CurrentUser) -> UserSettingsOut:
    return UserSettingsOut.model_validate(user)


@router.patch("/me/settings", response_model=UserSettingsOut)
async def update_settings(
    body: UserSettingsIn, user: CurrentUser, db: DbSession
) -> UserSettingsOut:
    changes = body.model_dump(exclude_none=True)
    for key, value in changes.items():
        setattr(user, key, value)
    if changes:
        db.add(AuditEvent(user_id=user.id, action="user.settings_updated", details=changes))
        await db.commit()
        await db.refresh(user)
    return UserSettingsOut.model_validate(user)
