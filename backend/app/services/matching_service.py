"""Score catalog jobs for one user and store the results.

* Incremental run (scheduled): jobs imported since the user's cursor.
* Full run (new matching cycle after a resume/preference change): every recent job; matches
  from the previous cycle are deleted once the new cycle is complete.

Concurrency: a run claims the user via ``job_preferences.matching_started_at`` (atomic UPDATE);
a second run for the same user exits immediately. If the cycle changes mid-run, the caller is
told to run again.
"""

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import and_, delete, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.logging import get_logger
from app.models import Job, JobEmbedding, JobLink, JobMatch, JobPreference, JobReview, Resume
from app.models.job import AvailabilityStatus
from app.models.mixins import utcnow
from app.schemas.job_preference import JobCriteria
from app.services import similarity
from app.services.job_demand import UserDemand
from app.services.job_text import sha256_hex
from app.services.matching import SCORING_VERSION, CandidateProfile, score_job
from app.services.preference_service import MATCHING_STALE_AFTER

log = get_logger(__name__)
WRITE_BATCH = 200
EMBED_BATCH = 64


@dataclass
class MatchingOutcome:
    status: str  # done | busy | not_configured | needs_resume | failed
    scored: int = 0
    rerun_full: bool = False
    ai_score: list[uuid.UUID] | None = None


async def _claim(db: AsyncSession, user_id: uuid.UUID) -> bool:
    now = utcnow()
    result = await db.execute(
        update(JobPreference)
        .where(
            JobPreference.user_id == user_id,
            or_(
                JobPreference.matching_started_at.is_(None),
                JobPreference.matching_started_at < now - MATCHING_STALE_AFTER,
            ),
        )
        .values(matching_started_at=now)
        .returning(JobPreference.id)
    )
    claimed = result.first() is not None
    await db.commit()
    return claimed


async def _release(db: AsyncSession, user_id: uuid.UUID, **values: object) -> None:
    await db.execute(
        update(JobPreference)
        .where(JobPreference.user_id == user_id)
        .values(matching_started_at=None, **values)
    )
    await db.commit()


async def _similarities(
    db: AsyncSession, settings: Settings, profile_text: str, jobs: list[Job]
) -> list[float]:
    texts = [similarity.job_embedding_text(j.title, j.company, j.description) for j in jobs]
    spec = similarity.embedding_spec(settings)
    if spec is None or not jobs:
        return similarity.tfidf_similarities(profile_text, texts)
    try:
        model = similarity.embeddings_factory(settings, spec)
        key = str(spec)
        hashes = [sha256_hex(t) for t in texts]
        cached = {
            row.job_id: row
            for row in (
                await db.execute(
                    select(JobEmbedding).where(
                        JobEmbedding.model == key, JobEmbedding.job_id.in_([j.id for j in jobs])
                    )
                )
            ).scalars()
        }
        vectors: dict[uuid.UUID, list[float]] = {
            jid: list(row.vector)
            for jid, row in cached.items()
            if row.text_hash == hashes[[j.id for j in jobs].index(jid)]
        }
        todo = [
            (j, t, h) for j, t, h in zip(jobs, texts, hashes, strict=True) if j.id not in vectors
        ]
        for i in range(0, len(todo), EMBED_BATCH):
            part = todo[i : i + EMBED_BATCH]
            embedded = await model.aembed_documents([t for _, t, _ in part])
            rows = []
            for (job, _, h), vec in zip(part, embedded, strict=True):
                vectors[job.id] = vec
                rows.append({"job_id": job.id, "model": key, "text_hash": h, "vector": vec})
            stmt = insert(JobEmbedding).values(rows)
            await db.execute(
                stmt.on_conflict_do_update(
                    index_elements=["job_id", "model"],
                    set_={"text_hash": stmt.excluded.text_hash, "vector": stmt.excluded.vector},
                )
            )
            await db.commit()
        profile_vec = await model.aembed_query(profile_text[:6000])
        return similarity.embedding_similarities(profile_vec, [vectors[j.id] for j in jobs])
    except Exception as exc:
        await db.rollback()
        log.warning("embeddings_failed_fallback_tfidf", error=type(exc).__name__, model=str(spec))
        return similarity.tfidf_similarities(profile_text, texts)


async def run_matching(
    db: AsyncSession, settings: Settings, user_id: uuid.UUID, *, full: bool
) -> MatchingOutcome:
    if not await _claim(db, user_id):
        return MatchingOutcome("busy")
    try:
        return await _run(db, settings, user_id, full=full)
    except Exception as exc:
        await db.rollback()
        log.warning("matching_failed", user_id=str(user_id), error=type(exc).__name__)
        await _release(
            db, user_id, matching_error="Matching failed. It will be retried automatically."
        )
        raise


async def _run(
    db: AsyncSession, settings: Settings, user_id: uuid.UUID, *, full: bool
) -> MatchingOutcome:
    prefs = (
        await db.execute(select(JobPreference).where(JobPreference.user_id == user_id))
    ).scalar_one()
    if not prefs.preferences_json:
        await _release(db, user_id)
        return MatchingOutcome("not_configured")
    resume = (
        await db.execute(
            select(Resume).where(Resume.user_id == user_id, Resume.is_active.is_(True))
        )
    ).scalar_one_or_none()
    if resume is None:
        await _release(db, user_id)
        return MatchingOutcome("needs_resume")

    criteria = JobCriteria.model_validate(prefs.preferences_json)
    cycle = prefs.match_cycle
    full = full or prefs.matched_cycle < cycle
    started = utcnow()
    cutoff = started - timedelta(days=settings.job_stale_after_days)

    # Scored this cycle by the current engine. Matches from an older SCORING_VERSION count as
    # unscored, so a deploy that changes scoring re-scores them in place (nothing disappears).
    already_scored = exists().where(
        JobMatch.user_id == user_id,
        JobMatch.job_id == Job.id,
        JobMatch.match_cycle == cycle,
        JobMatch.scoring_version == SCORING_VERSION,
    )
    # Relevant jobs first, then the cap: the catalog is shared by every user's demand, so a cap
    # on all recent jobs would hide most of this user's matches behind other users' listings.
    # Pass 1 scans light columns only; pass 2 loads full rows for the newest candidates.
    demand = UserDemand.from_criteria(criteria)
    scan = select(
        Job.id, Job.title, Job.location, Job.country, Job.posted_at, Job.first_imported_at
    ).where(
        Job.availability_status.in_([AvailabilityStatus.UNKNOWN, AvailabilityStatus.OPEN]),
        or_(Job.posted_at.is_(None), Job.posted_at >= cutoff),
        ~already_scored,
    )
    if not full and prefs.discovery_cursor is not None:
        scan = scan.where(Job.first_imported_at > prefs.discovery_cursor)
    scanned = (await db.execute(scan)).all()
    newest_import = max((r.first_imported_at for r in scanned), default=None)
    candidate_ids = [
        r.id
        for r in sorted(
            (
                r
                for r in scanned
                if demand.matches(r.title, r.location, r.country, loose_remote=True)
            ),
            key=lambda r: (r.posted_at is not None, r.posted_at or started),
            reverse=True,
        )
    ]
    jobs: list[Job] = []
    for i in range(0, len(candidate_ids), 1000):
        if len(jobs) >= settings.match_max_candidates:
            break
        batch = list(
            (await db.execute(select(Job).where(Job.id.in_(candidate_ids[i : i + 1000])))).scalars()
        )
        batch.sort(key=lambda j: (j.posted_at is not None, j.posted_at or started), reverse=True)
        jobs += [j for j in batch if demand.matches(j.title, j.location, j.country, j.description)]
    jobs = jobs[: settings.match_max_candidates]
    # Jobs the user added from a link or acted on (shortlisted, selected, applied) are always
    # scored (whatever the demand filter, age or cap), so they stay visible in every new cycle.
    from app.services.discovery_service import KEPT_DECISIONS

    seen = {j.id for j in jobs}
    linked = (
        await db.execute(
            select(Job).where(
                or_(
                    Job.id.in_(
                        select(JobLink.job_id).where(
                            JobLink.user_id == user_id, JobLink.job_id.is_not(None)
                        )
                    ),
                    Job.id.in_(
                        select(JobReview.job_id).where(
                            JobReview.user_id == user_id, JobReview.decision.in_(KEPT_DECISIONS)
                        )
                    ),
                ),
                ~already_scored,
            )
        )
    ).scalars()
    jobs += [j for j in linked if j.id not in seen]
    profile = CandidateProfile.build(resume.structured_content or {}, criteria)
    rows = await _score_and_store(db, settings, user_id, cycle, profile, jobs)

    # Re-read: preferences may have changed while we were scoring.
    current = (
        await db.execute(select(JobPreference).where(JobPreference.user_id == user_id))
    ).scalar_one()
    rerun = current.match_cycle != cycle
    values: dict[str, object] = {
        "last_discovery_at": started,
        "matching_error": None,
    }
    if not rerun:
        if full:
            await db.execute(
                delete(JobMatch).where(JobMatch.user_id == user_id, JobMatch.match_cycle < cycle)
            )
            values["matched_cycle"] = cycle
        if newest_import is not None and (
            current.discovery_cursor is None or newest_import > current.discovery_cursor
        ):
            values["discovery_cursor"] = newest_import
        elif current.discovery_cursor is None:
            values["discovery_cursor"] = started
    await _release(db, user_id, **values)
    log.info("matching_finished", user_id=str(user_id), full=full, scored=len(rows), cycle=cycle)

    ai_score = await _ai_scoring_candidates(db, settings, user_id, cycle) if not rerun else []
    return MatchingOutcome("done", scored=len(rows), rerun_full=rerun, ai_score=ai_score)


async def _score_and_store(
    db: AsyncSession,
    settings: Settings,
    user_id: uuid.UUID,
    cycle: int,
    profile: CandidateProfile,
    jobs: list[Job],
) -> list[dict[str, object]]:
    sims = await _similarities(db, settings, profile.profile_text, jobs)
    rows: list[dict[str, object]] = []
    for job, sim in zip(jobs, sims, strict=True):
        r = score_job(profile, job, similarity=sim)
        rows.append(
            {
                "user_id": user_id,
                "job_id": job.id,
                "match_cycle": cycle,
                "overall_score": r.overall_score,
                "dimension_scores": r.dimension_scores,
                "strengths": r.strengths,
                "gaps": r.gaps,
                "mismatches": r.mismatches,
                "recommendation": r.recommendation.value,
                "explanation": r.explanation,
                "scoring_model": None,
                "excluded": r.excluded,
                "mandatory_failed": r.mandatory_failed,
                "scoring_version": r.scoring_version,
            }
        )
    for i in range(0, len(rows), WRITE_BATCH):
        stmt_ins = insert(JobMatch).values(rows[i : i + WRITE_BATCH])
        ex = stmt_ins.excluded
        await db.execute(
            stmt_ins.on_conflict_do_update(
                constraint="uq_job_matches_user_job",
                set_={c: getattr(ex, c) for c in rows[0] if c not in ("user_id", "job_id")}
                | {"updated_at": func.now()},
            )
        )
        await db.commit()
    return rows


async def score_jobs_for_user(
    db: AsyncSession, settings: Settings, user_id: uuid.UUID, jobs: list[Job]
) -> str:
    """Score a few jobs for one user now, in the current cycle (no matching-run claim needed:
    the upsert is idempotent and a concurrent run simply re-scores the same rows).
    Returns done | not_configured | needs_resume."""
    prefs = (
        await db.execute(select(JobPreference).where(JobPreference.user_id == user_id))
    ).scalar_one_or_none()
    if prefs is None or not prefs.preferences_json:
        return "not_configured"
    resume = (
        await db.execute(
            select(Resume).where(Resume.user_id == user_id, Resume.is_active.is_(True))
        )
    ).scalar_one_or_none()
    if resume is None:
        return "needs_resume"
    criteria = JobCriteria.model_validate(prefs.preferences_json)
    profile = CandidateProfile.build(resume.structured_content or {}, criteria)
    await _score_and_store(db, settings, user_id, prefs.match_cycle, profile, jobs)
    return "done"


async def _ai_scoring_candidates(
    db: AsyncSession, settings: Settings, user_id: uuid.UUID, cycle: int
) -> list[uuid.UUID]:
    """Best rule-based matches not yet scored by the decision model. Matches that fail a
    must-have or are from excluded companies are skipped: the AI score can't change those."""
    if settings.match_ai_scores_per_run <= 0:
        return []
    from app.services.llm_service import LLMTask, task_status

    if not task_status(settings)[LLMTask.MATCH_SCORING.value]["enabled"]:
        return []
    stmt = (
        select(JobMatch.id)
        .where(
            JobMatch.user_id == user_id,
            JobMatch.match_cycle == cycle,
            JobMatch.scoring_model.is_(None),
            JobMatch.excluded.is_(False),
            JobMatch.mandatory_failed.is_(False),
        )
        .order_by(JobMatch.overall_score.desc())
        .limit(settings.match_ai_scores_per_run)
    )
    return list((await db.execute(stmt)).scalars())


async def users_due_for_discovery(db: AsyncSession) -> list[uuid.UUID]:
    """Users whose scheduled run is due; advances their next run time."""
    from app.services.discovery_schedule import next_run_after

    now = utcnow()
    due = (
        (
            await db.execute(
                select(JobPreference)
                .where(
                    JobPreference.preferences_json != {},
                    JobPreference.next_discovery_at <= now,
                )
                .with_for_update(skip_locked=True)
            )
        )
        .scalars()
        .all()
    )
    for prefs in due:
        prefs.next_discovery_at = next_run_after(
            now, prefs.ingestion_interval_hours, prefs.preferred_time, prefs.timezone
        )
    await db.commit()
    return [p.user_id for p in due]


async def users_needing_rescore(db: AsyncSession) -> list[uuid.UUID]:
    """Users needing a full run while nothing is running for them: their current cycle never
    finished (lost task, crash), or their matches were scored by an older engine version."""
    stale = utcnow() - MATCHING_STALE_AFTER
    outdated = exists().where(
        JobMatch.user_id == JobPreference.user_id,
        JobMatch.match_cycle == JobPreference.match_cycle,
        JobMatch.scoring_version != SCORING_VERSION,
    )
    rows = await db.execute(
        select(JobPreference.user_id).where(
            JobPreference.preferences_json != {},
            or_(JobPreference.matched_cycle < JobPreference.match_cycle, outdated),
            or_(
                JobPreference.matching_started_at.is_(None),
                JobPreference.matching_started_at < stale,
            ),
            JobPreference.updated_at < utcnow() - timedelta(minutes=5),
            exists().where(
                and_(Resume.user_id == JobPreference.user_id, Resume.is_active.is_(True))
            ),
        )
    )
    return list(rows.scalars())
