import hashlib
import uuid

from fastapi import APIRouter, HTTPException, Request, Response, status

from app.api.deps import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    AppSettings,
    AuthServiceDep,
    CurrentAuth,
    RedisClient,
)
from app.logging import get_logger
from app.schemas.auth import (
    MagicLinkAccepted,
    MagicLinkRequest,
    RevokedCount,
    SessionOut,
    VerifyRequest,
)
from app.schemas.user import UserOut
from app.services.auth_service import InvalidMagicLink
from app.utils import rate_limit
from app.utils.request import client_ip
from app.utils.security import csrf_token_for_session, normalize_email

router = APIRouter(prefix="/auth", tags=["auth"])
log = get_logger(__name__)

_INVALID_LINK = "This sign-in link is invalid or has expired. Request a new one."


def _too_many(retry_after: int) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="Too many requests. Please wait and try again.",
        headers={"Retry-After": str(retry_after)},
    )


def _set_session_cookies(response: Response, token: str, settings: AppSettings) -> None:
    max_age = settings.session_absolute_ttl_hours * 3600
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    # Readable by the frontend so it can echo it in the X-CSRF-Token header.
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token_for_session(token),
        max_age=max_age,
        httponly=False,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def _clear_session_cookies(response: Response, settings: AppSettings) -> None:
    for name in (SESSION_COOKIE, CSRF_COOKIE):
        response.delete_cookie(name, path="/", secure=settings.cookie_secure, samesite="lax")


@router.post("/magic-link", response_model=MagicLinkAccepted, status_code=status.HTTP_202_ACCEPTED)
async def request_magic_link(
    body: MagicLinkRequest,
    request: Request,
    auth: AuthServiceDep,
    redis: RedisClient,
    settings: AppSettings,
) -> MagicLinkAccepted:
    ip = client_ip(request)
    email = normalize_email(body.email)
    email_key = hashlib.sha256(email.encode()).hexdigest()

    ip_limit = await rate_limit.hit(
        redis,
        f"magic:ip:{ip}",
        settings.magic_link_limit_per_ip,
        settings.magic_link_limit_per_ip_window_s,
    )
    if not ip_limit.allowed:
        raise _too_many(ip_limit.retry_after_s)
    email_limit = await rate_limit.hit(
        redis,
        f"magic:email:{email_key}",
        settings.magic_link_limit_per_email,
        settings.magic_link_limit_per_email_window_s,
    )
    if not email_limit.allowed:
        # Same limit applies to every address, so a 429 reveals nothing about account existence.
        raise _too_many(email_limit.retry_after_s)

    issued = await auth.issue_magic_link(email, ip)
    if issued is not None:
        from app.workers.tasks import send_magic_link_email

        send_magic_link_email.delay(email, issued.link, settings.magic_link_ttl_minutes)
    return MagicLinkAccepted()


@router.post("/verify", response_model=UserOut)
async def verify_magic_link(
    body: VerifyRequest,
    request: Request,
    response: Response,
    auth: AuthServiceDep,
    redis: RedisClient,
    settings: AppSettings,
) -> UserOut:
    ip = client_ip(request)
    limit = await rate_limit.hit(
        redis,
        f"verify:ip:{ip}",
        settings.verify_limit_per_ip,
        settings.verify_limit_per_ip_window_s,
    )
    if not limit.allowed:
        raise _too_many(limit.retry_after_s)
    try:
        created = await auth.consume_magic_link(body.token, ip, request.headers.get("user-agent"))
    except InvalidMagicLink:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_INVALID_LINK) from None
    _set_session_cookies(response, created.token, settings)
    return UserOut.model_validate(created.user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    ctx: CurrentAuth, request: Request, auth: AuthServiceDep, settings: AppSettings
) -> Response:
    await auth.logout(ctx.session, client_ip(request))
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_session_cookies(response, settings)
    return response


@router.get("/sessions", response_model=list[SessionOut])
async def list_sessions(ctx: CurrentAuth, auth: AuthServiceDep) -> list[SessionOut]:
    sessions = await auth.list_sessions(ctx.user.id)
    return [
        SessionOut.model_validate(s).model_copy(update={"current": s.id == ctx.session.id})
        for s in sessions
    ]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: uuid.UUID,
    ctx: CurrentAuth,
    request: Request,
    auth: AuthServiceDep,
    settings: AppSettings,
) -> Response:
    if not await auth.revoke_session(ctx.user.id, session_id, client_ip(request)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    if session_id == ctx.session.id:
        _clear_session_cookies(response, settings)
    return response


@router.post("/sessions/revoke-others", response_model=RevokedCount)
async def revoke_other_sessions(
    ctx: CurrentAuth, request: Request, auth: AuthServiceDep
) -> RevokedCount:
    count = await auth.revoke_other_sessions(ctx.user.id, ctx.session.id, client_ip(request))
    return RevokedCount(revoked=count)
