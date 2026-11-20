import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, IPvAnyAddress


class MagicLinkRequest(BaseModel):
    email: EmailStr = Field(max_length=320)


class MagicLinkAccepted(BaseModel):
    message: str = "If that address can sign in, a link is on its way. Check your inbox."


class VerifyRequest(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    user_agent: str | None
    ip_address: IPvAnyAddress | None
    current: bool = False


class RevokedCount(BaseModel):
    revoked: int
