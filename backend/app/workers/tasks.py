import asyncio
import html as html_lib
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

from redis.asyncio import Redis
from sqlalchemy import delete, or_

from app.config import get_settings
from app.database import task_session
from app.logging import get_logger
from app.models import MagicLinkToken, UserSession
from app.models.mixins import utcnow
from app.utils.email import send_email
from app.workers.celery_app import celery_app

log = get_logger(__name__)


def _magic_link_bodies(link: str, ttl_minutes: int) -> tuple[str, str]:
    text = (
        "Use the link below to sign in to ApplyWise.\n\n"
        f"{link}\n\n"
        f"The link expires in {ttl_minutes} minutes and can be used once. "
        "If you did not request it, you can ignore this email."
    )
    safe_link = html_lib.escape(link, quote=True)
    html = (
        "<p>Use the button below to sign in to ApplyWise.</p>"
        f'<p><a href="{safe_link}" style="display:inline-block;padding:10px 16px;'
        'background:#2563eb;color:#fff;border-radius:6px;text-decoration:none">'
        "Sign in to ApplyWise</a></p>"
        f"<p>The link expires in {ttl_minutes} minutes and can be used once. "
        "If you did not request it, you can ignore this email.</p>"
    )
    return text, html


@celery_app.task(
    bind=True,
    autoretry_for=(OSError, TimeoutError),
    retry_backoff=True,
    retry_kwargs={"max_retries": 4},
    # Don't deliver a link that would already be expired by the time it arrives.
    expires=600,
)
def send_magic_link_email(self, email: str, link: str, ttl_minutes: int) -> None:  # noqa: ARG001
    text, html = _magic_link_bodies(link, ttl_minutes)
    asyncio.run(send_email(email, "Your ApplyWise sign-in link", text, html))


async def _purge() -> tuple[int, int]:
    now = utcnow()
    async with task_session() as session:
        tokens = await session.execute(
            delete(MagicLinkToken).where(MagicLinkToken.expires_at < now - timedelta(days=1))
        )
        sessions = await session.execute(
            delete(UserSession).where(
                or_(
                    UserSession.expires_at < now - timedelta(days=30),
                    UserSession.revoked_at < now - timedelta(days=30),
                )
            )
        )
        await session.commit()
        return tokens.rowcount or 0, sessions.rowcount or 0


@celery_app.task
def purge_expired_auth_records() -> dict[str, int]:
    tokens, sessions = asyncio.run(_purge())
    log.info("purged_auth_records", tokens=tokens, sessions=sessions)
    return {"tokens": tokens, "sessions": sessions}


@celery_app.task(
    bind=True,
    autoretry_for=(OSError,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
    soft_time_limit=600,
)
def extract_resume(self, resume_id: str) -> str:  # noqa: ARG001
    """Structure a pending resume with the configured LLM. Idempotent (claims pending only)."""
    from app.services.resume_service import run_extraction

    async def _run() -> str:
        async with task_session() as db:
            return await run_extraction(db, get_settings(), uuid.UUID(resume_id))

    return asyncio.run(_run())


@celery_app.task
def requeue_stuck_extractions() -> int:
    """Recover extractions lost to worker crashes or dropped messages."""
    from app.services.resume_service import find_stuck_extractions

    async def _run() -> list[uuid.UUID]:
        async with task_session() as db:
            return await find_stuck_extractions(db)

    ids = asyncio.run(_run())
    for rid in ids:
        extract_resume.delay(str(rid))
    if ids:
        log.info("requeued_stuck_extractions", count=len(ids))
    return len(ids)


# --- Job discovery (milestone 3) -----------------------------------------------------------
def _job_source():  # type: ignore[no-untyped-def]
    from app.services.job_sources.huggingface import HuggingFaceJobsSource

    return HuggingFaceJobsSource(get_settings())


@celery_app.task(
    bind=True,
    autoretry_for=(OSError, TimeoutError),
    retry_backoff=60,
    retry_kwargs={"max_retries": 3},
    soft_time_limit=3000,
)
def ingest_catalog(self) -> dict[str, int | str]:  # noqa: ARG001
    """Scheduled shared import: new listings for everyone's preferences, read once."""
    from app.services.ingestion_service import scheduled_ingestion

    async def _run() -> dict[str, int | str]:
        async with task_session() as db:
            run = await scheduled_ingestion(db, get_settings(), _job_source())
            return {"status": run.status, "kept": run.rows_kept, "inserted": run.inserted}

    return asyncio.run(_run())


@celery_app.task(soft_time_limit=3000)
def ingest_for_user(user_id: str) -> dict[str, int | str]:
    """Import recent listings for one user's (new) preferences.

    Never raises: a failed import must not stop the matching step chained after it, which
    then scores whatever the catalog already has.
    """
    from app.services.ingestion_service import backfill_for_user

    async def _run() -> dict[str, int | str]:
        async with task_session() as db:
            run = await backfill_for_user(db, get_settings(), _job_source(), uuid.UUID(user_id))
            return {"status": run.status, "kept": run.rows_kept, "inserted": run.inserted}

    try:
        return asyncio.run(_run())
    except Exception as exc:
        log.warning("user_backfill_failed", error=type(exc).__name__)
        return {"status": "failed", "kept": 0, "inserted": 0}


@celery_app.task(soft_time_limit=1800)
def run_matching(user_id: str, full: bool = False) -> str:
    from app.services.matching_service import run_matching as _run_matching

    async def _run():  # type: ignore[no-untyped-def]
        async with task_session() as db:
            return await _run_matching(db, get_settings(), uuid.UUID(user_id), full=full)

    outcome = asyncio.run(_run())
    if outcome.rerun_full:
        run_matching.delay(user_id, True)
    elif outcome.ai_score:
        ai_score_matches.delay(user_id, [str(m) for m in outcome.ai_score])
    return outcome.status


@celery_app.task(soft_time_limit=900)
def ai_score_matches(user_id: str, match_ids: list[str]) -> int:
    from app.services.match_scoring import score_matches

    async def _run() -> int:
        async with task_session() as db:
            return await score_matches(
                db, get_settings(), uuid.UUID(user_id), [uuid.UUID(m) for m in match_ids]
            )

    return asyncio.run(_run())


@celery_app.task
def dispatch_due_discovery() -> dict[str, int]:
    """Start scheduled per-user runs, and recover cycles whose re-scoring was lost."""
    from app.services.matching_service import users_due_for_discovery, users_needing_rescore

    async def _run() -> tuple[list[uuid.UUID], list[uuid.UUID]]:
        async with task_session() as db:
            return await users_due_for_discovery(db), await users_needing_rescore(db)

    due, rescore = asyncio.run(_run())
    for uid in rescore:
        run_matching.delay(str(uid), True)
    for uid in set(due) - set(rescore):
        run_matching.delay(str(uid), False)
    return {"due": len(due), "rescore": len(rescore)}


@celery_app.task
def mark_stale_jobs() -> int:
    from app.services.ingestion_service import mark_stale_jobs as _mark

    async def _run() -> int:
        async with task_session() as db:
            return await _mark(db, get_settings())

    return asyncio.run(_run())


@celery_app.task(soft_time_limit=600)
def tailor_resume(application_id: str) -> str:
    from app.services.application_service import run_tailoring

    async def _run() -> str:
        async with task_session() as db:
            return await run_tailoring(db, get_settings(), uuid.UUID(application_id))

    return asyncio.run(_run())


@celery_app.task(soft_time_limit=300)
def write_cover_letter(application_id: str) -> str:
    from app.services.cover_letter_service import run_cover_letter

    async def _run() -> str:
        async with task_session() as db:
            return await run_cover_letter(db, get_settings(), uuid.UUID(application_id))

    return asyncio.run(_run())


@celery_app.task(soft_time_limit=180)
def read_job_link(link_id: str) -> str:
    import httpx

    from app.services.job_link_service import run_read_link

    async def _run() -> str:
        async with task_session() as db, httpx.AsyncClient() as client:
            return await run_read_link(db, get_settings(), uuid.UUID(link_id), client=client)

    return asyncio.run(_run())


@celery_app.task
def requeue_stuck_tailoring() -> int:
    from app.services.application_service import requeue_stuck_tailoring as _requeue

    async def _run() -> list[uuid.UUID]:
        async with task_session() as db:
            return await _requeue(db)

    ids = asyncio.run(_run())
    for app_id in ids:
        tailor_resume.delay(str(app_id))

    # Pasted job links whose read was lost (worker crash, dropped message).
    from app.services.job_link_service import stuck_links

    async def _links() -> list[uuid.UUID]:
        async with task_session() as db:
            return await stuck_links(db)

    links = asyncio.run(_links())
    for link_id in links:
        read_job_link.delay(str(link_id))
    return len(ids) + len(links)


# --- Browser sessions (M5) ---------------------------------------------------------------------

# One polling chain per session: the chain owning this key reschedules itself; other dispatches
# (user actions) run one step and leave the polling to the owner, or take over if it died.
_CHAIN_KEY = "browser:chain:{}"


@asynccontextmanager
async def _worker_redis() -> AsyncIterator[Redis]:
    # Each task runs its own event loop, so it gets its own client.
    client = Redis.from_url(get_settings().redis_url, decode_responses=True)
    try:
        yield client
    finally:
        await client.aclose()


async def _keep_chain(redis: Redis, session_id: str, chain_id: str | None, ttl: int) -> str | None:
    key = _CHAIN_KEY.format(session_id)
    if chain_id and await redis.get(key) == chain_id:
        await redis.expire(key, ttl)
        return chain_id
    new_id = uuid.uuid4().hex
    if await redis.set(key, new_id, nx=True, ex=ttl):
        return new_id
    return None


@celery_app.task
def advance_browser_session(session_id: str, chain_id: str | None = None) -> bool:
    from app.services.browser.provider import get_browser_provider
    from app.services.browser.session_service import advance_session

    settings = get_settings()
    provider = get_browser_provider()
    if provider is None:
        return False

    async def _run() -> str | None:
        async with task_session() as db, _worker_redis() as redis:
            more = await advance_session(db, settings, provider, redis, uuid.UUID(session_id))
            if not more:
                if chain_id and await redis.get(_CHAIN_KEY.format(session_id)) == chain_id:
                    await redis.delete(_CHAIN_KEY.format(session_id))
                return None
            return await _keep_chain(
                redis, session_id, chain_id, settings.browser_poll_interval_s * 10 + 30
            )

    next_chain = asyncio.run(_run())
    if next_chain:
        advance_browser_session.apply_async(
            (session_id, next_chain), countdown=settings.browser_poll_interval_s
        )
    return next_chain is not None


@celery_app.task
def stop_browser_session(session_id: str) -> bool:
    from app.services.browser.provider import get_browser_provider
    from app.services.browser.session_service import stop_at_provider

    async def _run() -> bool:
        async with task_session() as db, _worker_redis() as redis:
            return await stop_at_provider(db, get_browser_provider(), redis, uuid.UUID(session_id))

    return asyncio.run(_run())


@celery_app.task
def reconcile_browser_sessions() -> dict[str, int]:
    from app.services.browser.provider import get_browser_provider
    from app.services.browser.session_service import reconcile

    async def _run():  # type: ignore[no-untyped-def]
        async with task_session() as db:
            return await reconcile(db, get_settings(), get_browser_provider())

    result = asyncio.run(_run())
    for sid in result.to_advance:
        advance_browser_session.delay(str(sid))
    for sid in result.to_stop:
        stop_browser_session.delay(str(sid))
    return {
        "ended": len(result.ended),
        "advanced": len(result.to_advance),
        "stopping": len(result.to_stop),
    }
