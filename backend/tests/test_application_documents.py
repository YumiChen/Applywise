"""Resume/cover letter files for the browser agent, closed jobs, and the review setting."""

import json
import uuid

import httpx
import pytest
from httpx import AsyncClient
from pydantic import SecretStr

from app.config import get_settings
from app.database import get_sessionmaker
from app.services.browser.provider import BrowserProviderError, FileToUpload
from app.services.browser.session_service import stop_at_provider
from app.services.cover_letter_service import run_cover_letter, unsupported_numbers
from tests.conftest import BrowserQueue, FakeBrowserProvider, FakeChatModel, Outbox
from tests.test_applications import A
from tests.test_browser_sessions import _advance, _app, _post, _provider, _ready_app

J = "/api/v1/jobs"
LETTER = (
    "Dear Hiring Manager,\n\nI am applying for this role. My experience building web "
    "applications matches what your team needs.\n\nSincerely,\nJane Doe"
)


@pytest.fixture
def letter_llm(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """AI for cover letters only (tailoring stays manual). Returns a setter for its output."""
    from app.services import llm_service

    settings = get_settings()
    monkeypatch.setattr(settings, "llm_model_cover_letter", "openai:test-model")
    monkeypatch.setattr(settings, "openai_api_key", SecretStr("sk-test"))
    holder = {"model": FakeChatModel(result={"text": LETTER})}
    monkeypatch.setattr(llm_service, "chat_model_factory", lambda _s, _spec: holder["model"])

    def set_model(result: object) -> FakeChatModel:
        holder["model"] = FakeChatModel(result=result)
        return holder["model"]

    return set_model


async def _start(client: AsyncClient, h: dict, app_id: str, fake, redis) -> str:  # type: ignore[no-untyped-def]
    r = await _post(client, h, app_id, "start")
    assert r.status_code == 200, r.text
    sid = r.json()["browser"]["id"]
    assert await _advance(fake, redis, sid) is True
    return sid


async def _write_letter(app_id: str) -> str:
    async with get_sessionmaker()() as db:
        return await run_cover_letter(db, get_settings(), uuid.UUID(app_id))


async def test_resume_pdf_is_uploaded_attached_and_deleted(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, redis, fake_browser: FakeBrowserProvider
) -> None:
    h, app_id = await _ready_app(client, outbox, "docs@example.com")
    sid = await _start(client, h, app_id, fake_browser, redis)

    [(workspace, name, content)] = fake_browser.uploads
    assert workspace == "ws-1" and name == "Jane Doe Resume.pdf"
    assert content.startswith(b"%PDF")
    run = fake_browser.created[0]
    assert run["workspace_id"] == "ws-1" and run["files"] == ["file-1"]
    assert "uploads/Jane Doe Resume.pdf" in run["task"]
    # Consents needed to apply are ticked by default (never marketing opt-ins).
    assert "tick the checkboxes needed to apply" in run["task"]
    assert "(required or optional)" in run["task"]
    b = (await _app(client, app_id))["browser"]
    assert b["files"] == [{"kind": "resume", "name": "Jane Doe Resume.pdf"}]

    # A follow-up run reuses the uploaded file (same content: no new upload).
    await _post(client, h, app_id, "take-control")
    await _advance(fake_browser, redis, sid)
    await _post(client, h, app_id, "hand-back")
    assert await _advance(fake_browser, redis, sid) is True
    assert len(fake_browser.uploads) == 1
    assert fake_browser.created[1]["files"] == ["file-1"]
    assert "Jane Doe Resume.pdf" in fake_browser.created[1]["task"]

    # The user can download the same PDF.
    r = await client.get(f"{A}/{app_id}/resume.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert 'filename="Jane Doe Resume.pdf"' in r.headers["content-disposition"]

    # Closing the browser deletes the files at the provider.
    await _post(client, h, app_id, "stop")
    async with get_sessionmaker()() as db:
        assert await stop_at_provider(db, fake_browser, redis, uuid.UUID(sid)) is True
    assert fake_browser.deleted_workspaces == [("ws-1", ["uploads/Jane Doe Resume.pdf"])]


async def test_upload_failure_runs_without_files(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, redis, fake_browser: FakeBrowserProvider
) -> None:
    fake_browser.upload_error = BrowserProviderError("nope", retryable=True)
    h, app_id = await _ready_app(client, outbox, "noupload@example.com")
    await _start(client, h, app_id, fake_browser, redis)
    run = fake_browser.created[0]
    assert run["files"] == []
    assert "None available" in run["task"]


async def test_closed_job_closes_browser_and_application(  # type: ignore[no-untyped-def]
    client: AsyncClient,
    outbox: Outbox,
    redis,
    fake_browser: FakeBrowserProvider,
    browser_queue: BrowserQueue,
) -> None:
    h, app_id = await _ready_app(client, outbox, "closed@example.com")
    job_id = (await _app(client, app_id))["job"]["id"]
    sid = await _start(client, h, app_id, fake_browser, redis)
    fake_browser.finish(
        "run-1",
        {
            "outcome": "job_closed",
            "message": "The posting says it is no longer accepting applications.",
        },
    )
    assert await _advance(fake_browser, redis, sid) is False

    app = await _app(client, app_id)
    assert app["status"] == "cancelled" and app["cancel_reason"] == "job_closed"
    assert app["browser"]["status"] == "ended" and app["browser"]["end_reason"] == "job_closed"
    assert browser_queue.stop == [sid]  # the browser is closed to stop its fees

    # The job moves from Selected to Closed.
    summary = (await client.get(f"{J}/summary")).json()
    assert summary["counts"]["selected"] == 0 and summary["counts"]["closed"] == 1
    items = (await client.get(J, params={"view": "closed"})).json()["items"]
    assert [i["id"] for i in items] == [job_id]
    assert items[0]["availability_status"] == "expired"


async def test_cover_letter_written_reviewed_and_used(  # type: ignore[no-untyped-def]
    client: AsyncClient,
    outbox: Outbox,
    redis,
    fake_browser: FakeBrowserProvider,
    browser_queue: BrowserQueue,
    letter_llm,
) -> None:
    h, app_id = await _ready_app(client, outbox, "letter@example.com")
    sid = await _start(client, h, app_id, fake_browser, redis)
    fake_browser.finish(
        "run-1", {"outcome": "needs_cover_letter", "message": "The form requires a cover letter."}
    )
    assert await _advance(fake_browser, redis, sid) is False
    app = await _app(client, app_id)
    assert app["browser"]["control"] == "waiting"
    assert app["cover_letter"]["status"] == "generating"
    assert browser_queue.cover_letters == [app_id]

    model = letter_llm({"text": LETTER})
    assert await _write_letter(app_id) == "review"  # review is on by default
    prompt = model.calls[0][1].content
    assert "<job>" in prompt and "Jane Doe" in prompt
    app = await _app(client, app_id)
    assert app["review_cover_letters"] is True
    assert app["cover_letter"]["text"].startswith("Dear Hiring Manager")
    assert app["browser"]["control"] == "waiting"  # nothing happens until approval

    # The user edits and approves it: the AI continues with it.
    edited = LETTER.replace("this role", "the Senior Engineer role")
    r = await client.post(f"{A}/{app_id}/cover-letter/approve", json={"text": edited}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["cover_letter"]["status"] == "approved"
    assert r.json()["browser"]["control"] == "resuming"
    assert browser_queue.advance[-1] == sid
    assert await _advance(fake_browser, redis, sid) is True
    run = fake_browser.created[1]
    assert "the Senior Engineer role" in run["task"]
    assert [u[1] for u in fake_browser.uploads] == [
        "Jane Doe Resume.pdf",
        "Jane Doe Cover Letter.pdf",
    ]
    assert run["files"] == ["file-1", "file-2"]

    r = await client.get(f"{A}/{app_id}/cover-letter.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")

    # A later request reuses the approved letter at once.
    fake_browser.finish("run-2", {"outcome": "needs_cover_letter", "message": "Again."})
    assert await _advance(fake_browser, redis, sid) is True
    assert len(fake_browser.created) == 3
    assert browser_queue.cover_letters == [app_id]


async def test_cover_letter_without_review_and_settings(  # type: ignore[no-untyped-def]
    client: AsyncClient,
    outbox: Outbox,
    redis,
    fake_browser: FakeBrowserProvider,
    browser_queue: BrowserQueue,
    letter_llm,
) -> None:
    h, app_id = await _ready_app(client, outbox, "noreview@example.com")
    assert (await client.get("/api/v1/users/me/settings")).json() == {
        "review_cover_letters": True,
        "accept_application_consents": True,
        "fill_cover_letters": True,
        "auto_submit_applications": False,
    }
    r = await client.patch(
        "/api/v1/users/me/settings",
        json={"review_cover_letters": False, "accept_application_consents": False},
        headers=h,
    )
    assert r.status_code == 200
    assert r.json()["review_cover_letters"] is False
    assert r.json()["accept_application_consents"] is False

    sid = await _start(client, h, app_id, fake_browser, redis)
    assert "do not tick terms, privacy policy" in fake_browser.created[0]["task"]
    fake_browser.finish("run-1", {"outcome": "needs_cover_letter", "message": "Required."})
    await _advance(fake_browser, redis, sid)

    # A number the resume doesn't support always needs a look, even without review.
    letter_llm({"text": LETTER.replace("applications", "applications for 9000 users")})
    assert await _write_letter(app_id) == "review"
    app = await _app(client, app_id)
    assert "9000" in app["cover_letter"]["error"]

    r = await client.post(f"{A}/{app_id}/cover-letter/regenerate", headers=h)
    assert r.json()["cover_letter"]["status"] == "generating"
    letter_llm({"text": LETTER})
    assert await _write_letter(app_id) == "approved"
    app = await _app(client, app_id)
    assert app["browser"]["control"] == "resuming"
    assert browser_queue.advance[-1] == sid


async def test_cover_letter_failure_allows_writing_it(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, redis, fake_browser: FakeBrowserProvider
) -> None:
    h, app_id = await _ready_app(client, outbox, "manualletter@example.com")
    sid = await _start(client, h, app_id, fake_browser, redis)
    fake_browser.finish("run-1", {"outcome": "needs_cover_letter", "message": "Required."})
    await _advance(fake_browser, redis, sid)
    assert await _write_letter(app_id) == "failed"  # no AI configured
    app = await _app(client, app_id)
    assert "Write the cover letter" in app["cover_letter"]["error"]
    assert app["ai_cover_letters_enabled"] is False

    r = await client.post(
        f"{A}/{app_id}/cover-letter/approve", json={"text": "Too short"}, headers=h
    )
    assert r.status_code == 422
    r = await client.post(f"{A}/{app_id}/cover-letter/approve", json={"text": LETTER}, headers=h)
    assert r.json()["browser"]["control"] == "resuming"


def test_unsupported_numbers() -> None:
    assert unsupported_numbers("Cut costs by 40% for 12 teams", ["Cut costs 40%"]) == {"12"}


async def test_browser_use_cloud_uploads_and_deletes_files() -> None:
    seen: list[tuple[str, str, dict | None, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.method == "POST" else None
        seen.append((request.method, request.url.path, body, dict(request.headers)))
        if request.url.host == "storage.example.com":
            return httpx.Response(200)
        if request.url.path.endswith("/workspaces"):
            return httpx.Response(201, json={"id": "ws-9"})
        if request.url.path.endswith("/files/upload"):
            return httpx.Response(
                200,
                json={
                    "files": [
                        {
                            "id": "up-1",
                            "name": "CV.pdf",
                            "path": "uploads/CV.pdf",
                            "uploadUrl": "https://storage.example.com/put?sig=1",
                        }
                    ]
                },
            )
        if request.url.path.endswith("/runs"):
            return httpx.Response(201, json={"id": "r1", "sessionId": "s1"})
        return httpx.Response(204)

    provider = _provider(handler)
    assert await provider.create_workspace() == "ws-9"
    [up] = await provider.upload_files("ws-9", [FileToUpload(name="CV.pdf", content=b"%PDF-x")])
    assert up.id == "up-1" and up.path == "uploads/CV.pdf"
    await provider.create_run(
        task="t",
        session_id=None,
        output_schema={},
        keep_alive_s=60,
        max_cost_usd=1,
        workspace_id="ws-9",
        attached_file_ids=["up-1"],
    )
    await provider.delete_workspace("ws-9", ["uploads/CV.pdf"])

    upload = seen[1]
    assert upload[2]["files"] == [{"name": "CV.pdf", "size": 6, "contentType": "application/pdf"}]
    put = seen[2]
    assert put[0] == "PUT" and "x-browser-use-api-key" not in put[3]  # presigned: no API key
    assert put[3]["content-type"] == "application/pdf"
    run = seen[3][2]
    assert run["workspaceId"] == "ws-9" and run["attachedFileIds"] == ["up-1"]
    assert [(m, p) for m, p, _, _ in seen[4:]] == [
        ("DELETE", "/api/v4/workspaces/ws-9/files"),
        ("DELETE", "/api/v4/workspaces/ws-9"),
    ]


async def _set(client: AsyncClient, h: dict, **settings: bool) -> None:
    r = await client.patch("/api/v1/users/me/settings", json=settings, headers=h)
    assert r.status_code == 200, r.text


async def test_never_submits_unless_turned_on(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, redis, fake_browser: FakeBrowserProvider
) -> None:
    h, app_id = await _ready_app(client, outbox, "nosubmit@example.com")
    await _start(client, h, app_id, fake_browser, redis)
    task = fake_browser.created[0]["task"]
    assert "NEVER submit the application" in task and "without submitting" in task
    assert "Submitting: the candidate asked you" not in task


async def test_auto_submit(  # type: ignore[no-untyped-def]
    client: AsyncClient,
    outbox: Outbox,
    redis,
    fake_browser: FakeBrowserProvider,
    browser_queue: BrowserQueue,
) -> None:
    h, app_id = await _ready_app(client, outbox, "submit@example.com")
    await _set(client, h, auto_submit_applications=True)
    app = await _app(client, app_id)
    assert app["auto_submit_applications"] is True
    sid = await _start(client, h, app_id, fake_browser, redis)
    task = fake_browser.created[0]["task"]
    assert "Submitting: the candidate asked you" in task and "NEVER submit" not in task
    assert "exactly once" in task

    fake_browser.finish(
        "run-1",
        {
            "outcome": "submitted",
            "message": "Submitted the application.",
            "filled_fields": ["Full name"],
            "confirmation": "Thanks for applying! We'll be in touch.",
        },
    )
    assert await _advance(fake_browser, redis, sid) is False
    app = await _app(client, app_id)
    assert app["status"] == "submitted" and app["submitted_at"]
    b = app["browser"]
    assert b["status"] == "ended" and b["end_reason"] == "submitted"
    assert b["confirmation"] == "Thanks for applying! We'll be in touch."
    assert browser_queue.stop == [sid]  # the browser closes: no more fees

    # A submitted application can't be cancelled, and unselecting the job leaves it alone.
    r = await client.post(f"{A}/{app_id}/cancel", headers=h)
    assert r.json()["code"] == "submitted"
    job_id = app["job"]["id"]
    r = await client.put(f"{J}/{job_id}/review", json={"decision": "rejected"}, headers=h)
    assert r.status_code == 200, r.text
    assert (await _app(client, app_id))["status"] == "submitted"


async def test_cover_letters_turned_off(  # type: ignore[no-untyped-def]
    client: AsyncClient,
    outbox: Outbox,
    redis,
    fake_browser: FakeBrowserProvider,
    browser_queue: BrowserQueue,
) -> None:
    h, app_id = await _ready_app(client, outbox, "noletters@example.com")
    await _set(client, h, fill_cover_letters=False)
    sid = await _start(client, h, app_id, fake_browser, redis)
    task = fake_browser.created[0]["task"]
    assert "leave cover letter fields empty" in task and 'needs_cover_letter":' not in task

    # Even if the agent asks anyway, no letter is written.
    fake_browser.finish("run-1", {"outcome": "needs_cover_letter", "message": "Cover letter?"})
    await _advance(fake_browser, redis, sid)
    app = await _app(client, app_id)
    assert app["browser"]["outcome"] == "needs_user"
    assert app["cover_letter"] is None and browser_queue.cover_letters == []
