"""Helpers for job discovery tests: a fake source and quick user setup through the API."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient

from app.config import get_settings
from app.database import get_sessionmaker
from app.models.mixins import utcnow
from app.services.ingestion_service import run_ingestion
from app.services.job_demand import Demand
from app.services.job_sources import Chunk, Snapshot, SourceRecord
from app.services.job_sources.huggingface import record_from_row
from app.services.matching_service import MatchingOutcome
from app.services.matching_service import run_matching as _run_matching
from tests.factories import grounded_structured

P = "/api/v1/preferences"
J = "/api/v1/jobs"


def row(**kw: Any) -> dict[str, Any]:
    """A raw dataset row (same columns as feder-cr/jobs)."""
    base = {
        "url": f"https://jobs.example.com/{uuid.uuid4().hex[:10]}",
        "title": "Senior Backend Engineer",
        "company": "Initech",
        "location": "Toronto, Canada",
        "country": "CA",
        "posted_at": datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=2),
        "description": (
            "<p>We build data platforms in Python with FastAPI and PostgreSQL.</p>"
            "<ul><li>5+ years of experience building backend services</li>"
            "<li>Experience with Kubernetes and Docker</li></ul>"
            "<p>This is a full-time, hybrid role. Salary: $140,000 - $160,000 per year.</p>"
        ),
    }
    base.update(kw)
    return base


class FakeSource:
    name = "test:fake"

    def __init__(self, rows: list[dict[str, Any]], build: str = "build-1") -> None:
        self.rows = rows
        self.build = build

    def snapshot(self) -> Snapshot:
        now = utcnow()
        return Snapshot(
            build=self.build,
            built_at=now,
            chunks=[
                Chunk(
                    "jobs_0.parquet",
                    newest=now,
                    oldest=now - timedelta(days=1),
                    rows=len(self.rows),
                )
            ],
        )

    def read_chunk(self, snapshot: Snapshot, chunk: Chunk) -> Iterator[SourceRecord]:
        for r in self.rows:
            rec = record_from_row(r, build=snapshot.build, chunk=chunk.name)
            if rec is not None:
                yield rec


async def import_rows(rows: list[dict[str, Any]], demand: Demand, *, build: str = "build-1"):  # type: ignore[no-untyped-def]
    async with get_sessionmaker()() as db:
        return await run_ingestion(
            db,
            get_settings(),
            FakeSource(rows, build),
            trigger="scheduled",
            since=utcnow() - timedelta(days=3),
            demand=demand,
        )


def criteria(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "desired_titles": ["Backend Engineer"],
        "countries": ["CA"],
        "work_modes": ["remote", "hybrid"],
        "employment_types": ["full_time"],
        "salary": {"minimum": 120000, "currency": "USD"},
        "required_skills": ["Python"],
        "preferred_skills": ["Kubernetes"],
    }
    base.update(kw)
    return base


async def setup_user(
    client: AsyncClient,
    headers: dict[str, str],
    *,
    crit: dict[str, Any] | None = None,
    threshold: int = 50,
) -> str:
    """Active approved resume + saved preferences. Returns the user id."""
    r = await client.post(
        "/api/v1/resumes/manual",
        json={"label": "Main", "structured_content": grounded_structured()},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    r = await client.post(f"/api/v1/resumes/{r.json()['id']}/approve", json={}, headers=headers)
    assert r.status_code == 200, r.text
    r = await client.put(
        P,
        json={"criteria": crit or criteria(), "minimum_match_score": threshold},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    me = await client.get("/api/v1/users/me")
    return me.json()["id"]


async def match(user_id: str, *, full: bool = True) -> MatchingOutcome:
    async with get_sessionmaker()() as db:
        return await _run_matching(db, get_settings(), uuid.UUID(user_id), full=full)
