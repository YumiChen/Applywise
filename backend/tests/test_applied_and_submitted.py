"""Fixes: cover letter safety net, marking an application submitted, "already applied"."""

import uuid

from httpx import AsyncClient
from sqlalchemy import select, update

from app.database import get_sessionmaker
from app.models import JobPreference, JobReview
from app.schemas.job_preference import JobCriteria
from app.services.job_demand import Demand, UserDemand
from tests.conftest import BrowserQueue, FakeBrowserProvider, Outbox, login
from tests.job_helpers import J, criteria, import_rows, match, row, setup_user
from tests.test_application_documents import _start
from tests.test_applications import A
from tests.test_browser_sessions import _advance, _app, _ready_app


async def test_unanswered_cover_letter_field_gets_a_letter(  # type: ignore[no-untyped-def]
    client: AsyncClient,
    outbox: Outbox,
    redis,
    fake_browser: FakeBrowserProvider,
    browser_queue: BrowserQueue,
) -> None:
    """The agent sometimes lists an optional cover letter box as unanswered instead of asking."""
    h, app_id = await _ready_app(client, outbox, "safety@example.com")
    sid = await _start(client, h, app_id, fake_browser, redis)
    fake_browser.finish(
        "run-1",
        {
            "outcome": "needs_user",
            "message": "Filled; please review.",
            "filled_fields": ["Name", "Resume"],
            "unanswered_questions": [
                {"label": "Cover Letter", "field_type": "textarea", "required": False},
                {"label": "I agree to the terms", "field_type": "checkbox"},
            ],
        },
    )
    await _advance(fake_browser, redis, sid)
    app = await _app(client, app_id)
    assert app["browser"]["outcome"] == "needs_cover_letter"
    assert app["cover_letter"]["status"] == "generating"
    assert browser_queue.cover_letters == [app_id]


async def test_cover_letter_field_left_alone_when_turned_off(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, redis, fake_browser: FakeBrowserProvider
) -> None:
    h, app_id = await _ready_app(client, outbox, "nofill@example.com")
    await client.patch("/api/v1/users/me/settings", json={"fill_cover_letters": False}, headers=h)
    sid = await _start(client, h, app_id, fake_browser, redis)
    fake_browser.finish(
        "run-1",
        {
            "outcome": "form_filled",
            "message": "Done.",
            "unanswered_questions": [{"label": "Cover letter (optional)"}],
        },
    )
    await _advance(fake_browser, redis, sid)
    app = await _app(client, app_id)
    assert app["browser"]["outcome"] == "form_filled" and app["cover_letter"] is None
    assert app["status"] == "form_filled"


async def test_user_marks_application_submitted(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, redis, fake_browser: FakeBrowserProvider
) -> None:
    h, app_id = await _ready_app(client, outbox, "mine@example.com")
    sid = await _start(client, h, app_id, fake_browser, redis)
    fake_browser.finish("run-1", {"outcome": "form_filled", "message": "Ready to submit."})
    await _advance(fake_browser, redis, sid)

    r = await client.post(f"{A}/{app_id}/mark-submitted", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "submitted" and body["submitted_by"] == "user"
    assert body["submitted_at"] is not None
    assert body["browser"]["status"] == "ended"  # the browser is closed
    assert (await client.post(f"{A}/{app_id}/cancel", headers=h)).status_code == 409
    # Idempotent.
    assert (await client.post(f"{A}/{app_id}/mark-submitted", headers=h)).status_code == 200

    # Discover Jobs: the job moves from Selected to Applied.
    jobs = (await client.get(J, params={"view": "applied"})).json()["items"]
    assert [j["application"]["status"] for j in jobs] == ["submitted"]
    assert (await client.get(J, params={"view": "selected"})).json()["items"] == []


async def test_ready_application_can_be_marked_submitted(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox
) -> None:
    """Submitted without the AI (e.g. after closing the browser)."""
    h, app_id = await _ready_app(client, outbox, "ready@example.com")
    r = await client.post(f"{A}/{app_id}/mark-submitted", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "submitted"


async def test_mark_job_already_applied_elsewhere(client: AsyncClient, outbox: Outbox) -> None:
    h = await login(client, outbox, "elsewhere@example.com")
    uid = await setup_user(client, h)
    d = Demand((UserDemand.from_criteria(JobCriteria.model_validate(criteria())),))
    await import_rows([row(url="https://jobs.example.com/x")], d)
    await match(uid)
    [job] = (await client.get(J, params={"view": "to_review"})).json()["items"]

    r = await client.put(f"{J}/{job['id']}/review", json={"decision": "applied"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["review_decision"] == "applied" and r.json()["applied_elsewhere"] is True
    assert (await client.get(J, params={"view": "to_review"})).json()["items"] == []
    [applied] = (await client.get(J, params={"view": "applied"})).json()["items"]
    assert applied["applied_elsewhere"] is True and applied["application"] is None
    counts = (await client.get(f"{J}/summary")).json()["counts"]
    assert counts["applied"] == 1
    async with get_sessionmaker()() as db:
        review = (await db.execute(select(JobReview))).scalar_one()
        assert review.applied_elsewhere is True

        # Raising the threshold or a new matching cycle never hides it.
        await db.execute(
            update(JobPreference)
            .where(JobPreference.user_id == uuid.UUID(uid))
            .values(minimum_match_score=100, match_cycle=JobPreference.match_cycle + 1)
        )
        await db.commit()
    await match(uid, full=True)
    assert len((await client.get(J, params={"view": "applied"})).json()["items"]) == 1

    # Undo puts it back in review.
    assert (await client.delete(f"{J}/{job['id']}/review", headers=h)).status_code == 204
    assert (await client.get(J, params={"view": "applied"})).json()["items"] == []
