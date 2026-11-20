from sqlalchemy import func, select

from app.database import get_sessionmaker
from app.models import Job
from app.schemas.job_preference import JobCriteria
from app.services.job_demand import Demand, UserDemand
from tests.job_helpers import criteria, import_rows, row


def demand(**kw) -> Demand:  # type: ignore[no-untyped-def]
    return Demand((UserDemand.from_criteria(JobCriteria.model_validate(criteria(**kw))),))


async def jobs() -> list[Job]:
    async with get_sessionmaker()() as db:
        return list((await db.execute(select(Job).order_by(Job.title))).scalars())


async def test_import_is_idempotent_and_normalizes() -> None:
    rows = [row(), row(title="Backend Developer", url="https://jobs.example.com/b")]
    first = await import_rows(rows, demand())
    assert first.status == "succeeded" and first.inserted == 2 and first.updated == 0
    again = await import_rows(rows, demand())
    assert again.inserted == 0 and again.updated == 2
    stored = await jobs()
    assert len(stored) == 2
    job = stored[1]
    assert job.availability_status == "unknown"  # never assumed open
    assert job.description and "<p>" not in job.description
    assert job.salary_min == 140000 and job.currency == "CAD" and job.salary_period == "year"
    assert job.work_mode == "hybrid" and job.employment_type == "full_time"
    assert job.min_years_experience == 5 and job.seniority == "senior"
    assert job.job_url and job.job_url.startswith("https://jobs.example.com/")
    assert job.source_metadata["build"] == "build-1" and job.source_metadata["url"] == job.job_url
    assert job.source_updated_at is not None and job.last_imported_at is not None


async def test_reimport_updates_changed_listing() -> None:
    r = row(url="https://jobs.example.com/x")
    await import_rows([r], demand())
    before = (await jobs())[0]
    changed = {**r, "description": "Now remote-first. Python only."}
    await import_rows([changed], demand(), build="build-2")
    after = (await jobs())[0]
    assert after.id == before.id
    assert after.description_hash != before.description_hash
    assert after.work_mode == "remote"
    assert after.source_metadata["build"] == "build-2"
    assert after.first_imported_at == before.first_imported_at


async def test_only_rows_matching_someones_preferences_are_kept() -> None:
    rows = [
        row(title="Backend Engineer"),
        row(title="Pastry Chef"),
        row(title="Python Developer"),  # matches via required skill "Python" in the title
        row(url="not-a-url"),  # skipped: unusable link
        row(url=None),  # skipped: no link
    ]
    run = await import_rows(rows, demand())
    assert run.rows_scanned == 3 and run.rows_kept == 2
    assert {j.title for j in await jobs()} == {"Backend Engineer", "Python Developer"}


async def test_mandatory_location_filters_at_import() -> None:
    d = demand(mandatory=["location"], work_modes=["hybrid"])
    rows = [
        row(location="Toronto, Canada", country="CA"),
        row(location="Berlin", country="DE"),
        row(location="Ottawa, ON", country=None),  # province code -> Canada
        row(location="Mumbai", country="CA"),  # misattributed source country
    ]
    run = await import_rows(rows, d)
    assert run.rows_kept == 2
    assert {j.country for j in await jobs()} == {"CA"}


async def test_no_preferences_means_nothing_imported() -> None:
    run = await import_rows([row()], Demand(()))
    assert run.status == "succeeded" and run.rows_kept == 0
    async with get_sessionmaker()() as db:
        assert (await db.execute(select(func.count()).select_from(Job))).scalar_one() == 0
