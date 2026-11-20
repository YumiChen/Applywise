import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import UserProfile
from app.schemas.profile import ProfileIn, ProfileOut


class ProfileService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def _get(self, user_id: uuid.UUID) -> UserProfile | None:
        return (
            await self.db.execute(select(UserProfile).where(UserProfile.user_id == user_id))
        ).scalar_one_or_none()

    async def get(self, user_id: uuid.UUID) -> ProfileOut:
        profile = await self._get(user_id)
        if profile is None:
            return ProfileOut()
        return ProfileOut.model_validate(profile)

    async def upsert(self, user_id: uuid.UUID, data: ProfileIn) -> ProfileOut:
        profile = await self._get(user_id)
        if profile is None:
            profile = UserProfile(user_id=user_id)
            self.db.add(profile)
        profile.legal_name = _clean(data.legal_name)
        profile.preferred_name = _clean(data.preferred_name)
        profile.pronouns = _clean(data.pronouns)
        profile.contact_information = data.contact_information.model_dump()
        profile.career_summary = _clean(data.career_summary)
        await self.db.commit()
        await self.db.refresh(profile)
        return ProfileOut.model_validate(profile)


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None
