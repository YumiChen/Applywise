import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

from app.api.deps import AppSettings, CurrentUser, DbSession, RedisClient
from app.models import Job
from app.schemas.application import ApplicationBrief
from app.schemas.job import (
    DiscoverySummary,
    JobDetailOut,
    JobLinkDetailsIn,
    JobLinkOut,
    JobLinksIn,
    JobManualIn,
    JobPage,
    JobSummaryOut,
    MatchOut,
    ReviewIn,
)
from app.services.discovery_service import (
    DiscoveredJob,
    DiscoveryError,
    DiscoveryService,
    DiscoverySort,
    DiscoveryView,
    JobNotVisible,
)
from app.services.job_link_service import (
    MANUAL_SOURCE,
    JobLinkError,
    JobLinkService,
    ManualDetails,
)
from app.services.job_link_service import SOURCE as LINK_SOURCE
from app.services.job_sources.huggingface import SOURCE_NAME
from app.services.job_text import excerpt
from app.services.preference_service import PreferenceService

router = APIRouter(prefix="/jobs", tags=["jobs"])


def get_service(db: DbSession) -> DiscoveryService:
    return DiscoveryService(db)


Service = Annotated[DiscoveryService, Depends(get_service)]

_SOURCE_LABELS = {
    SOURCE_NAME: "Hugging Face · feder-cr/jobs",
    LINK_SOURCE: "Read from a pasted link",
    MANUAL_SOURCE: "Entered by you",
}


def _summary(d: DiscoveredJob) -> dict:  # type: ignore[type-arg]
    job, match = d.job, d.match
    return {
        "id": job.id,
        "title": job.title,
        "company": job.company,
        "location": job.location,
        "country": job.country,
        "work_mode": job.work_mode,
        "employment_type": job.employment_type,
        "seniority": job.seniority,
        "salary_min": job.salary_min,
        "salary_max": job.salary_max,
        "currency": job.currency,
        "salary_period": job.salary_period,
        "posted_at": job.posted_at,
        "availability_status": job.availability_status,
        "job_url": job.job_url,
        "excerpt": excerpt(job.description),
        "has_description": bool(job.description),
        "source": _SOURCE_LABELS.get(job.source, job.source),
        "from_link": d.from_link,
        "review_decision": d.review.decision if d.review else None,
        "applied_elsewhere": bool(d.review and d.review.applied_elsewhere),
        "application": (ApplicationBrief.model_validate(d.application) if d.application else None),
        "match": MatchOut.model_validate(match, from_attributes=True),
    }


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")


@router.get("", response_model=JobPage)
async def list_jobs(
    user: CurrentUser,
    svc: Service,
    view: DiscoveryView = DiscoveryView.TO_REVIEW,
    sort: DiscoverySort = DiscoverySort.SCORE,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> JobPage:
    items, total = await svc.list(user.id, view=view, sort=sort, limit=limit, offset=offset)
    return JobPage(
        items=[JobSummaryOut.model_validate(_summary(d)) for d in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/summary", response_model=DiscoverySummary)
async def discovery_summary(user: CurrentUser, svc: Service, db: DbSession) -> DiscoverySummary:
    prefs = await PreferenceService(db).get(user.id)
    top, _ = await svc.list(
        user.id, view=DiscoveryView.TO_REVIEW, sort=DiscoverySort.SCORE, limit=3, offset=0
    )
    catalog_last = (await db.execute(select(func.max(Job.last_imported_at)))).scalar_one()
    return DiscoverySummary(
        matching_status=prefs.matching_status,
        matching_error=prefs.matching_error,
        minimum_match_score=prefs.minimum_match_score,
        counts=await svc.counts(user.id),
        hidden_below_threshold=await svc.scored_below_threshold(user.id),
        last_discovery_at=prefs.last_discovery_at,
        next_discovery_at=prefs.next_discovery_at,
        catalog_last_imported_at=catalog_last,
        top_matches=[JobSummaryOut.model_validate(_summary(d)) for d in top],
    )


@router.post("/discover", status_code=status.HTTP_202_ACCEPTED)
async def discover_now(
    user: CurrentUser, db: DbSession, redis: RedisClient, settings: AppSettings
) -> JSONResponse:
    """Look for new listings now (rate limited per user)."""
    prefs = await PreferenceService(db).get(user.id)
    if not prefs.configured:
        return JSONResponse(
            {"detail": "Set your job preferences first.", "code": "not_configured"},
            status_code=status.HTTP_409_CONFLICT,
        )
    key = f"discover-now:{user.id}"
    cooldown = settings.discovery_manual_cooldown_minutes * 60
    if not await redis.set(key, "1", ex=cooldown, nx=True):
        ttl = await redis.ttl(key)
        return JSONResponse(
            {
                "detail": f"You can search again in {max(1, (ttl + 59) // 60)} min.",
                "code": "cooldown",
            },
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        )
    from app.workers import dispatch

    dispatch.start_discovery(user.id, backfill=True, full=False)
    return JSONResponse({"detail": "Searching for new jobs."}, status_code=202)


def _link_out(link: object, title: str | None) -> JobLinkOut:
    fields = set(JobLinkOut.model_fields) - {"job_title"}
    return JobLinkOut.model_validate({f: getattr(link, f) for f in fields} | {"job_title": title})


def _link_error(err: JobLinkError) -> JSONResponse:
    return JSONResponse({"detail": str(err), "code": err.code}, status_code=err.status)


@router.post("/links", status_code=status.HTTP_202_ACCEPTED, response_model=list[JobLinkOut])
async def add_links(
    body: JobLinksIn, user: CurrentUser, db: DbSession
) -> list[JobLinkOut] | JSONResponse:
    """Add jobs by their posting links. Each is read in the background, scored, and put in
    To review (mode "review") or Shortlisted (mode "shortlist")."""
    try:
        links = await JobLinkService(db).add(user.id, body.urls, body.mode)
    except JobLinkError as err:
        return _link_error(err)
    return [_link_out(link, None) for link in links]


def _details(body: JobLinkDetailsIn) -> ManualDetails:
    return ManualDetails(
        title=" ".join(body.title.split()),
        company=" ".join(body.company.split()) if body.company else None,
        location=" ".join(body.location.split()) if body.location else None,
        description=body.description.strip(),
    )


@router.post("/links/manual", status_code=status.HTTP_202_ACCEPTED, response_model=JobLinkOut)
async def add_manual_job(
    body: JobManualIn, user: CurrentUser, db: DbSession, settings: AppSettings
) -> JobLinkOut | JSONResponse:
    """Add a job from its description, typed or pasted by the user, and its application link
    (for sites with no readable job description). It is scored and placed like a read link."""
    try:
        link = await JobLinkService(db).add_manual(
            user.id, body.url, body.mode, _details(body), settings
        )
    except JobLinkError as err:
        return _link_error(err)
    return _link_out(link, body.title)


@router.get("/links", response_model=list[JobLinkOut])
async def list_links(user: CurrentUser, db: DbSession) -> list[JobLinkOut]:
    return [_link_out(link, title) for link, title in await JobLinkService(db).list(user.id)]


@router.post("/links/{link_id}/details", response_model=JobLinkOut)
async def enter_link_details(
    link_id: uuid.UUID,
    body: JobLinkDetailsIn,
    user: CurrentUser,
    db: DbSession,
    settings: AppSettings,
) -> JobLinkOut | JSONResponse:
    """Enter the details of a job whose link couldn't be read."""
    try:
        link = await JobLinkService(db).enter_details(
            user.id,
            link_id,
            _details(body),
            settings,
        )
    except JobLinkError as err:
        return _link_error(err)
    return _link_out(link, body.title)


@router.delete("/links/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_link(link_id: uuid.UUID, user: CurrentUser, db: DbSession) -> Response:
    try:
        await JobLinkService(db).remove(user.id, link_id)
    except JobLinkError as err:
        return _link_error(err)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{job_id}", response_model=JobDetailOut)
async def get_job(job_id: uuid.UUID, user: CurrentUser, svc: Service) -> JobDetailOut:
    try:
        d = await svc.get(user.id, job_id)
    except JobNotVisible:
        raise _not_found() from None
    return JobDetailOut.model_validate(
        {
            **_summary(d),
            "description": d.job.description,
            "source_metadata": {
                k: v for k, v in d.job.source_metadata.items() if k in ("build", "file", "url")
            },
            "last_imported_at": d.job.last_imported_at,
            "review_notes": d.review.notes if d.review else None,
        }
    )


@router.put("/{job_id}/review", response_model=JobSummaryOut)
async def review_job(
    job_id: uuid.UUID, body: ReviewIn, user: CurrentUser, svc: Service
) -> JobSummaryOut | JSONResponse:
    try:
        d = await svc.review(user.id, job_id, body.decision, body.notes)
    except JobNotVisible:
        raise _not_found() from None
    except DiscoveryError as err:
        return JSONResponse({"detail": str(err), "code": err.code}, status_code=err.status)
    return JobSummaryOut.model_validate(_summary(d))


@router.delete("/{job_id}/review", status_code=status.HTTP_204_NO_CONTENT)
async def clear_review(job_id: uuid.UUID, user: CurrentUser, svc: Service) -> Response:
    await svc.clear_review(user.id, job_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
