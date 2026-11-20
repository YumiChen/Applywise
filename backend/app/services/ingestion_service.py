"""Import listings from a JobSource into the shared catalog (idempotent upserts)."""

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import case, func, literal_column, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.logging import get_logger
from app.models import IngestionRun, Job, JobPreference
from app.models.job import AvailabilityStatus
from app.models.mixins import utcnow
from app.schemas.job_preference import JobCriteria
from app.services.geo import resolve_country
from app.services.job_demand import Demand, UserDemand
from app.services.job_features import extract_features
from app.services.job_sources import JobSource, SourceRecord
from app.services.job_text import normalize, sha256_hex, to_plain_text

log = get_logger(__name__)

BATCH_SIZE = 500


async def load_demand(db: AsyncSession, user_id: uuid.UUID | None = None) -> Demand:
    """Demand of every user with saved preferences (or just one user's)."""
    stmt = select(JobPreference.preferences_json).where(JobPreference.preferences_json != {})
    if user_id is not None:
        stmt = stmt.where(JobPreference.user_id == user_id)
    users = []
    for (raw,) in (await db.execute(stmt)).all():
        try:
            users.append(UserDemand.from_criteria(JobCriteria.model_validate(raw)))
        except ValueError:
            continue
    return Demand(tuple(users))


def dedupe_key(company: str | None, title: str, location: str | None) -> str:
    parts = [" ".join(normalize(p or "").split()) for p in (company, title, location)]
    return sha256_hex("|".join(parts))


def job_values(record: SourceRecord, source: str, built_at: datetime | None) -> dict[str, Any]:
    description = to_plain_text(record.description)
    # The location text beats the source column, which is sometimes wrong (raw value kept in
    # source_metadata["country_raw"]).
    country = resolve_country(record.country, record.location)
    features = extract_features(record.title, record.location, description, country)
    return {
        "source": source,
        "source_job_id": record.source_job_id,
        "source_metadata": {**record.metadata, "url": record.url},
        "source_updated_at": built_at,
        "title": record.title,
        "company": record.company,
        "description": description,
        "description_hash": sha256_hex(description) if description else None,
        "location": record.location,
        "country": country,
        "salary_min": features.salary_min,
        "salary_max": features.salary_max,
        "currency": features.currency,
        "salary_period": features.salary_period,
        "employment_type": features.employment_type,
        "work_mode": features.work_mode,
        "seniority": features.seniority,
        "min_years_experience": features.min_years_experience,
        "education_level": features.education_level,
        "job_url": record.url,
        "posted_at": record.posted_at,
        "dedupe_key": dedupe_key(record.company, record.title, record.location),
    }


async def upsert_jobs(
    db: AsyncSession, rows: list[dict[str, Any]], *, stale_after_days: int
) -> tuple[int, int]:
    """Insert new listings, refresh existing ones. Returns (inserted, updated)."""
    if not rows:
        return 0, 0
    # One row per key per statement (Postgres can't update the same row twice).
    unique = list({(r["source"], r["source_job_id"]): r for r in rows}.values())
    stmt = insert(Job).values(unique)
    ex = stmt.excluded
    fresh_cutoff = func.now() - timedelta(days=stale_after_days)
    refreshed = {
        col: getattr(ex, col) for col in unique[0] if col not in ("source", "source_job_id")
    }
    refreshed["last_imported_at"] = func.now()
    refreshed["updated_at"] = func.now()
    # Re-seen and recent again: a stale listing goes back to "unknown" (never to "open").
    refreshed["availability_status"] = case(
        (
            (Job.availability_status == AvailabilityStatus.STALE) & (ex.posted_at >= fresh_cutoff),
            AvailabilityStatus.UNKNOWN.value,
        ),
        else_=Job.availability_status,
    )
    stmt = stmt.on_conflict_do_update(constraint="uq_jobs_source_record", set_=refreshed).returning(
        literal_column("(xmax = 0)").label("inserted")
    )
    result = (await db.execute(stmt)).scalars().all()
    inserted = sum(1 for r in result if r)
    return inserted, len(result) - inserted


async def last_watermark(db: AsyncSession, source: str) -> datetime | None:
    return (
        await db.execute(
            select(func.max(IngestionRun.watermark)).where(
                IngestionRun.source == source,
                IngestionRun.trigger == "scheduled",
                IngestionRun.status == "succeeded",
            )
        )
    ).scalar_one_or_none()


async def run_ingestion(
    db: AsyncSession,
    settings: Settings,
    source: JobSource,
    *,
    trigger: str,
    since: datetime,
    demand: Demand,
    user_id: uuid.UUID | None = None,
) -> IngestionRun:
    """Import every chunk newer than ``since`` (capped), keeping rows that match ``demand``."""
    run = IngestionRun(source=source.name, trigger=trigger, user_id=user_id, status="running")
    db.add(run)
    await db.commit()
    try:
        if not demand:
            run.status = "succeeded"
            run.error = "No users have saved job preferences; nothing to import."
            return run
        snapshot = source.snapshot()
        run.build = snapshot.build
        chunks = [c for c in snapshot.chunks if c.newest > since]
        chunks = chunks[: settings.ingest_max_chunks_per_run]
        watermark = max((c.newest for c in chunks), default=since)
        batch: list[dict[str, Any]] = []
        for chunk in chunks:
            for record in source.read_chunk(snapshot, chunk):
                run.rows_scanned += 1
                if record.posted_at is not None and record.posted_at < since:
                    continue
                if not demand.matches(
                    record.title, record.location, record.country, record.description
                ):
                    continue
                run.rows_kept += 1
                batch.append(job_values(record, source.name, snapshot.built_at))
                if len(batch) >= BATCH_SIZE:
                    await _flush(db, settings, run, batch)
            run.chunks_read += 1
            await _flush(db, settings, run, batch)
        run.watermark = watermark
        run.status = "succeeded"
        return run
    except Exception as exc:
        await db.rollback()
        run.status = "failed"
        run.error = f"{type(exc).__name__}: {exc}"[:500]
        log.warning("ingestion_failed", source=source.name, error=type(exc).__name__)
        raise
    finally:
        run.finished_at = utcnow()
        db.add(run)
        await db.commit()
        log.info(
            "ingestion_finished",
            source=source.name,
            trigger=trigger,
            status=run.status,
            chunks=run.chunks_read,
            scanned=run.rows_scanned,
            kept=run.rows_kept,
            inserted=run.inserted,
            updated=run.updated,
        )


async def _flush(
    db: AsyncSession, settings: Settings, run: IngestionRun, batch: list[dict[str, Any]]
) -> None:
    if not batch:
        return
    inserted, updated = await upsert_jobs(db, batch, stale_after_days=settings.job_stale_after_days)
    run.inserted += inserted
    run.updated += updated
    batch.clear()
    await db.commit()


async def scheduled_ingestion(
    db: AsyncSession, settings: Settings, source: JobSource
) -> IngestionRun:
    floor = utcnow() - timedelta(hours=settings.ingest_max_lookback_hours)
    since = max(filter(None, [await last_watermark(db, source.name), floor]))
    return await run_ingestion(
        db, settings, source, trigger="scheduled", since=since, demand=await load_demand(db)
    )


async def backfill_for_user(
    db: AsyncSession, settings: Settings, source: JobSource, user_id: uuid.UUID
) -> IngestionRun:
    since = utcnow() - timedelta(hours=settings.ingest_backfill_hours)
    return await run_ingestion(
        db,
        settings,
        source,
        trigger="backfill",
        since=since,
        demand=await load_demand(db, user_id),
        user_id=user_id,
    )


async def mark_stale_jobs(db: AsyncSession, settings: Settings) -> int:
    cutoff = utcnow() - timedelta(days=settings.job_stale_after_days)
    result = await db.execute(
        update(Job)
        .where(Job.availability_status == AvailabilityStatus.UNKNOWN, Job.posted_at < cutoff)
        .values(availability_status=AvailabilityStatus.STALE)
    )
    await db.commit()
    return result.rowcount or 0
