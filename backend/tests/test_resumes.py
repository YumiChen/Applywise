import copy
import uuid
from datetime import timedelta

from httpx import AsyncClient
from sqlalchemy import select, update

from app.config import get_settings
from app.database import get_sessionmaker
from app.models import AuditEvent, LLMRun, Resume
from app.models.mixins import utcnow
from app.services.resume_service import find_stuck_extractions, run_extraction
from tests.conftest import ExtractionQueue, Outbox, login
from tests.factories import SAMPLE_RESUME_LINES, grounded_structured, make_docx, make_pdf

R = "/api/v1/resumes"


async def upload(client: AsyncClient, headers: dict, name="cv.pdf", data=None):  # type: ignore[no-untyped-def]
    data = data if data is not None else make_pdf(SAMPLE_RESUME_LINES)
    return await client.post(
        f"{R}/upload", files={"file": (name, data, "application/pdf")}, headers=headers
    )


async def extract(resume_id: str) -> str:
    async with get_sessionmaker()() as db:
        return await run_extraction(db, get_settings(), uuid.UUID(resume_id))


async def test_upload_without_ai_keeps_file_and_text(
    client: AsyncClient, outbox: Outbox, extraction_queue: ExtractionQueue
) -> None:
    h = await login(client, outbox, "noai@example.com")
    r = await upload(client, h)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["extraction_status"] == "failed"
    assert "isn't configured" in body["extraction_error"]
    assert body["structured_content"]["experience"] == []  # empty form to fill manually
    assert "Acme Analytics" in body["extracted_text"]
    assert body["has_original_file"] and body["approval_status"] == "draft"
    assert extraction_queue.ids == []


async def test_upload_extract_review_approve_flow(
    client: AsyncClient, outbox: Outbox, extraction_queue: ExtractionQueue, fake_llm
) -> None:  # type: ignore[no-untyped-def]
    model = fake_llm(result=grounded_structured())
    h = await login(client, outbox, "flow@example.com")
    r = await upload(client, h, "cv.docx", make_docx(SAMPLE_RESUME_LINES))
    rid = r.json()["id"]
    assert r.json()["extraction_status"] == "pending"
    assert extraction_queue.ids == [rid]

    # Editing/approving while extraction is pending is refused.
    assert (await client.post(f"{R}/{rid}/approve", json={}, headers=h)).json()["code"] == "busy"

    assert await extract(rid) == "completed"
    assert await extract(rid) == "skipped"  # idempotent
    assert len(model.calls) == 1
    # Prompt treats the resume as untrusted data.
    system, human = model.calls[0]
    assert "untrusted data" in system.content and "<resume_text>" in human.content

    body = (await client.get(f"{R}/{rid}")).json()
    assert body["extraction_status"] == "completed"
    assert body["structured_content"]["full_name"] == "Jane Doe"
    assert body["extraction_warnings"] == []
    assert body["generated_by"] == "llm:openai:test-model/resume_extraction@v2"

    # LLM execution metadata recorded, without content.
    async with get_sessionmaker()() as db:
        run = (await db.execute(select(LLMRun))).scalar_one()
    assert (run.task, run.status, run.model, run.input_tokens) == (
        "resume_extraction",
        "succeeded",
        "test-model",
        120,
    )

    # User edits the draft, then approves -> first approved resume becomes active.
    content = body["structured_content"]
    content["skills"].append("Leadership")
    r = await client.patch(f"{R}/{rid}", json={"structured_content": content}, headers=h)
    assert r.status_code == 200
    assert {w["path"] for w in r.json()["extraction_warnings"]} == {"skills[6]"}
    r = await client.post(f"{R}/{rid}/approve", json={}, headers=h)
    assert r.status_code == 200
    assert r.json()["approval_status"] == "approved" and r.json()["is_active"] is True


async def test_fabricated_extraction_is_flagged(
    client: AsyncClient, outbox: Outbox, fake_llm
) -> None:  # type: ignore[no-untyped-def]
    content = copy.deepcopy(grounded_structured())
    content["experience"][0]["achievements"].append("Grew revenue by 400%")
    fake_llm(result=content)
    h = await login(client, outbox, "fab@example.com")
    rid = (await upload(client, h)).json()["id"]
    await extract(rid)
    warnings = (await client.get(f"{R}/{rid}")).json()["extraction_warnings"]
    assert warnings == [
        {
            "path": "experience[0].achievements[2]",
            "value": "Grew revenue by 400%",
            "reason": "number_not_in_source",
        }
    ]


async def test_llm_failure_marks_failed_and_can_retry(
    client: AsyncClient, outbox: Outbox, extraction_queue: ExtractionQueue, fake_llm
) -> None:  # type: ignore[no-untyped-def]
    fake_llm(error=TimeoutError("provider timed out with key sk-secret"))
    h = await login(client, outbox, "fail@example.com")
    rid = (await upload(client, h)).json()["id"]
    assert await extract(rid) == "failed"
    body = (await client.get(f"{R}/{rid}")).json()
    assert body["extraction_status"] == "failed"
    assert "sk-secret" not in body["extraction_error"]  # provider details never leak
    async with get_sessionmaker()() as db:
        run = (await db.execute(select(LLMRun))).scalar_one()
    assert run.status == "failed" and run.error_type == "TimeoutError"

    fake_llm(result=grounded_structured())
    r = await client.post(f"{R}/{rid}/retry-extraction", headers=h)
    assert r.json()["extraction_status"] == "pending"
    assert extraction_queue.ids[-1] == rid
    assert await extract(rid) == "completed"


async def test_manual_resume_and_versioning(client: AsyncClient, outbox: Outbox) -> None:
    h = await login(client, outbox, "manual@example.com")
    r = await client.post(
        f"{R}/manual",
        json={"label": "Main", "structured_content": grounded_structured()},
        headers=h,
    )
    assert r.status_code == 201
    v1 = r.json()
    assert v1["version"] == 1 and v1["source"] == "manual" and v1["extraction_warnings"] == []

    # Empty manual resumes can't be approved.
    empty = (await client.post(f"{R}/manual", json={"label": "Empty"}, headers=h)).json()
    assert (await client.post(f"{R}/{empty['id']}/approve", json={}, headers=h)).json()[
        "code"
    ] == "empty"

    assert (await client.post(f"{R}/{v1['id']}/approve", json={}, headers=h)).json()["is_active"]

    # Approved versions are immutable.
    r = await client.patch(
        f"{R}/{v1['id']}", json={"structured_content": {"full_name": "X"}}, headers=h
    )
    assert r.status_code == 409 and r.json()["code"] == "immutable"
    # ...but can be relabelled.
    assert (await client.patch(f"{R}/{v1['id']}", json={"label": "Renamed"}, headers=h)).json()[
        "label"
    ] == "Renamed"

    # New version -> editable draft copy.
    v3 = (await client.post(f"{R}/{v1['id']}/new-version", headers=h)).json()
    assert v3["version"] == 3 and v3["approval_status"] == "draft"
    assert v3["source_resume_id"] == v1["id"]
    content = v3["structured_content"]
    content["summary"] = "Backend engineer building Python services."
    await client.patch(f"{R}/{v3['id']}", json={"structured_content": content}, headers=h)

    # Approving a successor of the active resume needs the workflow-reset confirmation.
    r = await client.post(f"{R}/{v3['id']}/approve", json={}, headers=h)
    assert r.status_code == 409 and r.json()["code"] == "confirmation_required"
    r = await client.post(
        f"{R}/{v3['id']}/approve", json={"confirm_workflow_reset": True}, headers=h
    )
    assert r.json()["is_active"] is True
    old = (await client.get(f"{R}/{v1['id']}")).json()
    assert old["approval_status"] == "superseded" and old["is_active"] is False
    # Master content of v1 is unchanged.
    assert old["structured_content"]["summary"] == grounded_structured()["summary"]

    async with get_sessionmaker()() as db:
        actions = (await db.execute(select(AuditEvent.action))).scalars().all()
    assert "workflow.reset_requested" in actions


async def test_switching_active_resume_requires_confirmation(
    client: AsyncClient, outbox: Outbox
) -> None:
    h = await login(client, outbox, "switch@example.com")
    ids = []
    for label in ("A", "B"):
        rid = (
            await client.post(
                f"{R}/manual",
                json={"label": label, "structured_content": grounded_structured()},
                headers=h,
            )
        ).json()["id"]
        await client.post(f"{R}/{rid}/approve", json={}, headers=h)
        ids.append(rid)
    a, b = ids
    assert (await client.get(f"{R}/{a}")).json()["is_active"]
    assert not (await client.get(f"{R}/{b}")).json()["is_active"]  # second approval doesn't steal

    r = await client.post(f"{R}/{b}/activate", json={}, headers=h)
    assert r.json()["code"] == "confirmation_required"
    r = await client.post(f"{R}/{b}/activate", json={"confirm_workflow_reset": True}, headers=h)
    assert r.json()["is_active"]
    assert not (await client.get(f"{R}/{a}")).json()["is_active"]

    drafts = (await client.post(f"{R}/manual", json={"label": "D"}, headers=h)).json()
    r = await client.post(
        f"{R}/{drafts['id']}/activate", json={"confirm_workflow_reset": True}, headers=h
    )
    assert r.json()["code"] == "not_approved"

    # Exactly one active.
    listing = (await client.get(R)).json()
    assert sum(x["is_active"] for x in listing) == 1


async def test_delete_and_download(client: AsyncClient, outbox: Outbox) -> None:
    h = await login(client, outbox, "files@example.com")
    pdf = make_pdf(SAMPLE_RESUME_LINES)
    rid = (await upload(client, h, "Jane Résumé.pdf", pdf)).json()["id"]

    r = await client.get(f"{R}/{rid}/file")
    assert r.status_code == 200 and r.content == pdf
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("attachment;")
    assert "filename*=UTF-8''Jane%20R%C3%A9sum%C3%A9.pdf" in r.headers["content-disposition"]

    async with get_sessionmaker()() as db:
        path = (await db.execute(select(Resume.storage_path))).scalar_one()
    from app.utils.storage import get_storage

    storage = get_storage()
    assert await storage.get(path) == pdf

    assert (await client.delete(f"{R}/{rid}", headers=h)).status_code == 204
    assert (await client.get(f"{R}/{rid}")).status_code == 404
    import pytest

    from app.utils.storage import StorageError

    with pytest.raises(StorageError):
        await storage.get(path)


async def test_cannot_delete_active_resume(client: AsyncClient, outbox: Outbox) -> None:
    h = await login(client, outbox, "keep@example.com")
    rid = (
        await client.post(
            f"{R}/manual", json={"structured_content": grounded_structured()}, headers=h
        )
    ).json()["id"]
    await client.post(f"{R}/{rid}/approve", json={}, headers=h)
    r = await client.delete(f"{R}/{rid}", headers=h)
    assert r.status_code == 409 and r.json()["code"] == "active"


async def test_invalid_upload_rejected(client: AsyncClient, outbox: Outbox) -> None:
    h = await login(client, outbox, "bad@example.com")
    r = await upload(client, h, "cv.pdf", b"not really a pdf at all, just text pretending")
    assert r.status_code == 422 and "don't match" in r.json()["detail"]


async def test_resume_isolation_between_users(client_factory, outbox: Outbox) -> None:  # type: ignore[no-untyped-def]
    async with client_factory() as alice, client_factory() as bob:
        ha = await login(alice, outbox, "alice-r@example.com")
        hb = await login(bob, outbox, "bob-r@example.com")
        rid = (await upload(alice, ha)).json()["id"]

        assert (await bob.get(R)).json() == []
        assert (await bob.get(f"{R}/{rid}")).status_code == 404
        assert (await bob.get(f"{R}/{rid}/file")).status_code == 404
        assert (
            await bob.patch(f"{R}/{rid}", json={"label": "pwned"}, headers=hb)
        ).status_code == 404
        assert (await bob.post(f"{R}/{rid}/approve", json={}, headers=hb)).status_code == 404
        assert (await bob.post(f"{R}/{rid}/new-version", headers=hb)).status_code == 404
        assert (await bob.delete(f"{R}/{rid}", headers=hb)).status_code == 404
        assert (await alice.get(f"{R}/{rid}")).json()["label"] == "cv"


async def test_stuck_extractions_are_recovered(
    client: AsyncClient, outbox: Outbox, fake_llm
) -> None:  # type: ignore[no-untyped-def]
    fake_llm(result=grounded_structured())
    h = await login(client, outbox, "stuck@example.com")
    rid = (await upload(client, h)).json()["id"]
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Resume).values(
                extraction_status="processing", extraction_started_at=utcnow() - timedelta(hours=1)
            )
        )
        await db.commit()
        assert [str(i) for i in await find_stuck_extractions(db)] == [rid]
    assert await extract(rid) == "completed"


async def test_capabilities_report_ai_status(client: AsyncClient, outbox: Outbox, fake_llm) -> None:  # type: ignore[no-untyped-def]
    await login(client, outbox, "caps@example.com")
    body = (await client.get("/api/v1/system/capabilities")).json()
    assert body["ai_tasks"]["resume_extraction"] == {"enabled": True, "model": "openai:test-model"}
    assert "sk-test" not in str(body)
