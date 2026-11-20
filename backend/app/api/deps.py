"""Shared FastAPI dependencies: DB, Redis, settings, authentication and CSRF."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.database import get_db
from app.models import User, UserSession
from app.services.auth_service import AuthService
from app.utils.redis import get_redis
from app.utils.security import constant_time_equals, csrf_token_for_session

SESSION_COOKIE = "aw_session"
CSRF_COOKIE = "aw_csrf"
CSRF_HEADER = "x-csrf-token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

DbSession = Annotated[AsyncSession, Depends(get_db)]
RedisClient = Annotated[Redis, Depends(get_redis)]
AppSettings = Annotated[Settings, Depends(get_settings)]


def get_auth_service(db: DbSession, settings: AppSettings) -> AuthService:
    return AuthService(db, settings)


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]


@dataclass(frozen=True)
class AuthContext:
    user: User
    session: UserSession
    session_token: str


_UNAUTHENTICATED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated"
)


async def get_auth_context(request: Request, auth: AuthServiceDep) -> AuthContext:
    token = request.cookies.get(SESSION_COOKIE)
    if not token or len(token) > 200:
        raise _UNAUTHENTICATED
    resolved = await auth.resolve_session(token)
    if resolved is None:
        raise _UNAUTHENTICATED
    session, user = resolved

    if request.method not in SAFE_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        if not sent or not constant_time_equals(sent, csrf_token_for_session(token)):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF check failed")

    return AuthContext(user=user, session=session, session_token=token)


CurrentAuth = Annotated[AuthContext, Depends(get_auth_context)]


async def get_current_user(ctx: CurrentAuth) -> User:
    return ctx.user


CurrentUser = Annotated[User, Depends(get_current_user)]
