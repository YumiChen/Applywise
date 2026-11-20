import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.config import get_settings
from app.database import get_sessionmaker
from app.models import JobMatch, Resume
from app.models.application import TRANSITIONS, ApplicationStatus, can_transition
from app.schemas.job_preference import JobCriteria
from app.services.application_service import run_tailoring
from app.services.job_demand import Demand, UserDemand
from app.services.llm_service import LLMCallError
from tests.conftest import Outbox, TailoringQueue, login
from tests.factories import grounded_structured
from tests.job_helpers import J, criteria, import_rows, match, row, setup_user

A = "/api/v1/applications"

PLAN = {
    "headline": "Senior Backend Engineer",
    "summary": "Backend engineer with 7 years of experience building Python services.",
    "skills": ["Rust", "FastAPI", "Python"],  # Rust isn't on the resume: dropped
    "technologies": [],
    "experience": [
        {
            "index": 0,
            "employer": "Made Up Inc",  # not part of the plan schema: ignored
            "achievements": [
                "Built FastAPI microservices handling 2 million requests per day",
                "Led migration of billing services to PostgreSQL, cutting costs by 75%",
            ],
            "technologies": ["FastAPI", "PostgreSQL"],
        },
        {"index": 9, "summary": "Out of range: ignored"},
    ],
    "project_order": [],
    "changes": ["Moved FastAPI work first"],
}


async def _ready_user(client: AsyncClient, outbox: Outbox, email: str) -> tuple[dict, str, str]:
    h = await login(client, outbox, email)
    uid = await setup_user(client, h, threshold=0)
    d = Demand((UserDemand.from_criteria(JobCriteria.model_validate(criteria())),))
    await import_rows([row(url=f"https://jobs.example.com/{uuid.uuid4().hex}")], d)
    await match(uid)
    job_id = (await client.get(J)).json()["items"][0]["id"]
    return h, uid, job_id


async def _select(client: AsyncClient, h: dict, job_id: str) -> dict:
    r = await client.put(f"{J}/{job_id}/review", json={"decision": "selected"}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def test_state_machine_is_closed() -> None:
    assert set(TRANSITIONS) == set(ApplicationStatus)
    assert not TRANSITIONS[ApplicationStatus.CANCELLED]
    assert not can_transition("tailoring_queued", "ready")  # approval can't be skipped
    assert can_transition("resume_review", "ready")


async def test_selection_without_ai_starts_manual_tailoring(
    client: AsyncClient, outbox: Outbox, tailoring_queue: TailoringQueue
) -> None:
    h, _, job_id = await _ready_user(client, outbox, "manual@example.com")
    job = await _select(client, h, job_id)
    assert job["application"]["status"] == "resume_review"
    assert tailoring_queue.ids == []

    app = (await client.get(f"{A}/{job['application']['id']}")).json()
    assert app["ai_tailoring_enabled"] is False
    tailored = app["tailored_resume"]
    assert tailored["resume_kind"] == "job_tailored"
    assert tailored["structured_content"]["full_name"] == "Jane Doe"
    assert tailored["extraction_warnings"] == []
    # Tailored resumes don't show up as master resumes.
    assert all(r["resume_kind"] == "master" for r in (await client.get("/api/v1/resumes")).json())
    events = (await client.get(f"{A}/{app['id']}/events")).json()
    assert [e["event_type"] for e in events] == ["application.created", "tailoring.manual"]


async def test_ai_tailoring_flow(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, tailoring_queue: TailoringQueue, fake_llm
) -> None:
    model = fake_llm(result=PLAN)
    h, _, job_id = await _ready_user(client, outbox, "tailor@example.com")
    job = await _select(client, h, job_id)
    app_id = job["application"]["id"]
    assert job["application"]["status"] == "tailoring_queued"
    assert tailoring_queue.ids == [app_id]

    async with get_sessionmaker()() as db:
        assert await run_tailoring(db, get_settings(), uuid.UUID(app_id)) == "resume_review"
        # A second delivery of the same task does nothing.
        assert await run_tailoring(db, get_settings(), uuid.UUID(app_id)) == "skipped"
    prompt = model.calls[0][1].content
    assert "We build data platforms" in prompt  # the job description is used
    assert "jane.doe@example.com" not in prompt and "Jane Doe" not in prompt

    app = (await client.get(f"{A}/{app_id}")).json()
    assert app["status"] == "resume_review"
    content = app["tailored_resume"]["structured_content"]
    # Facts come from the master, whatever the model says.
    assert content["full_name"] == "Jane Doe"
    assert content["contact"]["email"] == "jane.doe@example.com"
    assert [e["employer"] for e in content["experience"]] == [
        "Acme Analytics",
        "Globex Corporation",
    ]
    assert "Rust" not in content["skills"]
    assert content["skills"][:2] == ["FastAPI", "Python"]
    assert set(content["skills"]) == set(grounded_structured()["skills"])
    # The plan replaced "30%" with "75%": the original metric is added back.
    assert content["experience"][0]["achievements"][-1] == (
        "Led migration of billing services to PostgreSQL, cutting costs by 30%"
    )
    # The invented "75%" is flagged and must be acknowledged.
    reasons = {w["reason"] for w in app["tailored_resume"]["extraction_warnings"]}
    assert "number_not_in_source" in reasons
    assert app["approval_needs_acknowledgment"] is True

    r = await client.post(f"{A}/{app_id}/resume/approve", json={}, headers=h)
    assert r.status_code == 409 and r.json()["code"] == "warnings_unacknowledged"
    # Tailored resumes are approved through their application only.
    rid = app["tailored_resume"]["id"]
    r = await client.post(f"/api/v1/resumes/{rid}/approve", json={}, headers=h)
    assert r.status_code == 409 and r.json()["code"] == "tailored_resume"

    # Fix the claim, then approve.
    content["experience"][0]["achievements"][1] = (
        "Led migration of billing services to PostgreSQL, cutting costs by 30%"
    )
    r = await client.patch(
        f"/api/v1/resumes/{rid}", json={"structured_content": content}, headers=h
    )
    assert r.status_code == 200
    assert not any(w["reason"] == "number_not_in_source" for w in r.json()["extraction_warnings"])
    r = await client.post(f"{A}/{app_id}/resume/approve", json={}, headers=h)
    assert r.status_code == 200, r.text
    app = r.json()
    assert app["status"] == "ready" and app["resume_approved_at"]
    assert app["tailored_resume"]["approval_status"] == "approved"

    # Approved is immutable; revising makes a new draft to re-approve.
    r = await client.patch(
        f"/api/v1/resumes/{rid}", json={"structured_content": content}, headers=h
    )
    assert r.status_code == 409 and r.json()["code"] == "immutable"
    r = await client.post(f"{A}/{app_id}/resume/new-version", headers=h)
    assert r.status_code == 200
    app = r.json()
    assert app["status"] == "resume_review" and app["resume_approved_at"] is None
    assert app["tailored_resume"]["id"] != rid
    assert app["tailored_resume"]["approval_status"] == "draft"

    events = [e["event_type"] for e in (await client.get(f"{A}/{app_id}/events")).json()]
    assert events == [
        "application.created",
        "tailoring.started",
        "tailoring.completed",
        "resume.approved",
        "resume.new_version",
    ]


async def test_tailoring_failure_retry_and_manual(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, tailoring_queue: TailoringQueue, fake_llm
) -> None:
    fake_llm(error=LLMCallError("down"))
    h, _, job_id = await _ready_user(client, outbox, "fail@example.com")
    app_id = (await _select(client, h, job_id))["application"]["id"]
    async with get_sessionmaker()() as db:
        assert await run_tailoring(db, get_settings(), uuid.UUID(app_id)) == "tailoring_failed"
    app = (await client.get(f"{A}/{app_id}")).json()
    assert app["error"] and app["tailored_resume"] is None

    r = await client.post(f"{A}/{app_id}/tailor", json={"mode": "ai"}, headers=h)
    assert r.json()["status"] == "tailoring_queued"
    assert tailoring_queue.ids[-1] == app_id
    # Can't approve or re-tailor while queued.
    r = await client.post(f"{A}/{app_id}/resume/approve", json={}, headers=h)
    assert r.status_code == 409

    async with get_sessionmaker()() as db:
        await run_tailoring(db, get_settings(), uuid.UUID(app_id))
    r = await client.post(f"{A}/{app_id}/tailor", json={"mode": "manual"}, headers=h)
    assert r.status_code == 200
    assert r.json()["status"] == "resume_review"
    assert r.json()["tailored_resume"]["generated_by"] == "user"


async def test_cancel_during_tailoring_discards_result(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, fake_llm
) -> None:
    fake_llm(result=PLAN)
    h, uid, job_id = await _ready_user(client, outbox, "cancel@example.com")
    app_id = (await _select(client, h, job_id))["application"]["id"]
    r = await client.post(f"{A}/{app_id}/cancel", headers=h)
    assert r.json()["status"] == "cancelled" and r.json()["cancel_reason"] == "user_cancelled"
    async with get_sessionmaker()() as db:
        assert await run_tailoring(db, get_settings(), uuid.UUID(app_id)) == "skipped"
        kinds = (await db.execute(select(Resume.resume_kind))).scalars().all()
    assert "job_tailored" not in kinds

    # Starting again creates a fresh application; the cancelled one stays as history.
    r = await client.post(A, json={"job_id": job_id}, headers=h)
    assert r.status_code == 201 and r.json()["id"] != app_id
    assert len((await client.get(A)).json()) == 2


async def test_unselecting_and_profile_changes_cancel(client: AsyncClient, outbox: Outbox) -> None:
    h, _, job_id = await _ready_user(client, outbox, "unselect@example.com")
    app_id = (await _select(client, h, job_id))["application"]["id"]
    r = await client.put(f"{J}/{job_id}/review", json={"decision": "shortlisted"}, headers=h)
    assert r.json()["application"] is None
    app = (await client.get(f"{A}/{app_id}")).json()
    assert app["status"] == "cancelled" and app["cancel_reason"] == "job_unselected"

    # A new active resume cancels in-progress applications (history kept).
    app_id = (await _select(client, h, job_id))["application"]["id"]
    r = await client.post(
        "/api/v1/resumes/manual",
        json={"label": "Other", "structured_content": grounded_structured()},
        headers=h,
    )
    other = r.json()["id"]
    await client.post(f"/api/v1/resumes/{other}/approve", json={}, headers=h)
    r = await client.post(
        f"/api/v1/resumes/{other}/activate", json={"confirm_workflow_reset": True}, headers=h
    )
    assert r.status_code == 200
    app = (await client.get(f"{A}/{app_id}")).json()
    assert app["status"] == "cancelled" and app["cancel_reason"] == "career_profile_changed"


async def test_selection_requires_selected_job_and_isolation(
    client: AsyncClient, outbox: Outbox
) -> None:
    h, _, job_id = await _ready_user(client, outbox, "owner@example.com")
    r = await client.post(A, json={"job_id": job_id}, headers=h)
    assert r.status_code == 409 and r.json()["code"] == "not_selected"
    app_id = (await _select(client, h, job_id))["application"]["id"]

    await client.post("/api/v1/auth/logout", headers=h)
    h2 = await login(client, outbox, "intruder@example.com")
    assert (await client.get(f"{A}/{app_id}")).status_code == 404
    assert (await client.get(f"{A}/{app_id}/events")).status_code == 404
    assert (await client.post(f"{A}/{app_id}/cancel", headers=h2)).status_code == 404
    assert (await client.get(A)).json() == []


@pytest.mark.parametrize("decision", ["rejected", None])
async def test_clearing_selection_cancels(
    client: AsyncClient, outbox: Outbox, decision: str | None
) -> None:
    h, _, job_id = await _ready_user(client, outbox, f"clear-{decision}@example.com")
    app_id = (await _select(client, h, job_id))["application"]["id"]
    if decision is None:
        await client.delete(f"{J}/{job_id}/review", headers=h)
    else:
        await client.put(f"{J}/{job_id}/review", json={"decision": decision}, headers=h)
    assert (await client.get(f"{A}/{app_id}")).json()["status"] == "cancelled"
    async with get_sessionmaker()() as db:
        assert (await db.execute(select(JobMatch))).scalars().first() is not None
