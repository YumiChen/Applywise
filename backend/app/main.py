"""FastAPI application factory."""

import uuid
from urllib.parse import urlsplit

import structlog
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api import (
    answers,
    applications,
    auth,
    health,
    jobs,
    preferences,
    profile,
    resumes,
    system,
    users,
)
from app.config import get_settings
from app.logging import configure_logging, get_logger

API_PREFIX = "/api/v1"
log = get_logger(__name__)


def _origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    is_prod = settings.app_env == "production"

    app = FastAPI(
        title="ApplyWise API",
        version="0.1.0",
        docs_url=None if is_prod else "/api/docs",
        redoc_url=None,
        openapi_url=None if is_prod else "/api/openapi.json",
    )
    allowed_origin = _origin_of(settings.public_app_url)

    @app.middleware("http")
    async def request_context(request: Request, call_next):  # type: ignore[no-untyped-def]
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id[:64], path=request.url.path)

        # Defence in depth against cross-site requests (incl. login CSRF on /auth/verify):
        # browsers always send Origin on cross-origin unsafe requests.
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if origin and origin.lower() != allowed_origin:
                return JSONResponse({"detail": "Cross-origin request rejected"}, status_code=403)

        try:
            response = await call_next(request)
        except Exception:
            log.exception("unhandled_error")
            response = JSONResponse({"detail": "Internal server error"}, status_code=500)
        response.headers["X-Request-ID"] = request_id[:64]
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = response.headers.get("Cache-Control", "no-store")
        return response

    app.include_router(health.router)
    app.include_router(auth.router, prefix=API_PREFIX)
    app.include_router(users.router, prefix=API_PREFIX)
    app.include_router(profile.router, prefix=API_PREFIX)
    app.include_router(resumes.router, prefix=API_PREFIX)
    app.include_router(answers.router, prefix=API_PREFIX)
    app.include_router(preferences.router, prefix=API_PREFIX)
    app.include_router(jobs.router, prefix=API_PREFIX)
    app.include_router(applications.router, prefix=API_PREFIX)
    app.include_router(system.router, prefix=API_PREFIX)
    return app


app = create_app()
