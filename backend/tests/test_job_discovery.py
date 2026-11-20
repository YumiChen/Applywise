import uuid

from httpx import AsyncClient
from sqlalchemy import select, text

from app.database import get_sessionmaker
from app.models import AuditEvent, JobMatch, JobPreference
from app.schemas.job_preference import JobCriteria
from app.services.job_demand import Demand, UserDemand
from tests.conftest import DiscoveryQueue, Outbox, login
from tests.job_helpers import J, P, criteria, import_rows, match, row, setup_user

GOOD = dict(title="Senior Backend Engineer", url="https://jobs.example.com/good")
MEDIUM = dict(
    title="Backend Engineer",
    url="https://jobs.example.com/medium",
    description="Backend role using Java, Spring Boot, Oracle, Kafka. 10+ years of experience.",
)
REMOTE_DUP = dict(title="Senior Backend Engineer", url="https://other-board.example.org/good-copy")


async def seed() -> None:
    d = Demand((UserDemand.from_criteria(JobCriteria.model_validate(criteria())),))
    await import_rows([row(**GOOD), row(**MEDIUM), row(**REMOTE_DUP)], d)


async def test_preferences_validation(client: AsyncClient, outbox: Outbox) -> None:
    h = await login(client, outbox, "prefs@example.com")
    r = await client.get(P)
    assert r.status_code == 200 and r.json()["configured"] is False
    bad = await client.put(
        P, json={"criteria": criteria(desired_titles=[]), "minimum_match_score": 50}, headers=h
    )
    assert bad.status_code == 422
    bad = await client.put(P, json={"criteria": criteria(), "minimum_match_score": 101}, headers=h)
    assert bad.status_code == 422
    bad = await client.put(
        P,
        json={
            "criteria": criteria(industries=[], mandatory=["industries"]),
            "minimum_match_score": 5,
        },
        headers=h,
    )
    assert bad.status_code == 422
    bad = await client.put(
        P,
        json={"criteria": criteria(), "minimum_match_score": 50, "schedule": {"interval_hours": 5}},
        headers=h,
    )
    assert bad.status_code == 422
    # Protected characteristics simply aren't accepted.
    bad = await client.put(
        P, json={"criteria": criteria(gender="x"), "minimum_match_score": 50}, headers=h
    )
    assert bad.status_code == 422


async def test_first_save_backfills_then_changes_require_confirmation(
    client: AsyncClient, outbox: Outbox, discovery_queue: DiscoveryQueue
) -> None:
    h = await login(client, outbox, "confirm@example.com")
    uid = await setup_user(client, h)
    assert discovery_queue.calls == [(uid, True, True)]  # backfill + full score
    body = (await client.get(P)).json()
    assert body["configured"] and body["next_discovery_at"] is not None
    assert body["matching_status"] == "in_progress"

    # Threshold-only and schedule-only changes apply directly (no reset).
    r = await client.put(
        P,
        json={
            "criteria": criteria(),
            "minimum_match_score": 80,
            "schedule": {
                "interval_hours": 6,
                "preferred_time": "09:30",
                "timezone": "Europe/Paris",
            },
        },
        headers=h,
    )
    assert r.status_code == 200 and r.json()["minimum_match_score"] == 80
    assert r.json()["schedule"]["timezone"] == "Europe/Paris"
    assert len(discovery_queue.calls) == 1

    changed = {"criteria": criteria(desired_titles=["Data Engineer"]), "minimum_match_score": 80}
    r = await client.put(P, json=changed, headers=h)
    assert r.status_code == 409 and r.json()["code"] == "confirmation_required"
    r = await client.put(P, json={**changed, "confirm_workflow_reset": True}, headers=h)
    assert r.status_code == 200
    assert discovery_queue.calls[-1] == (uid, True, True)
    async with get_sessionmaker()() as db:
        prefs = (await db.execute(select(JobPreference))).scalar_one()
        assert prefs.match_cycle == 3  # first save + confirmed change (resume came first)
        actions = [a.action for a in (await db.execute(select(AuditEvent))).scalars()]
        assert "workflow.reset_requested" in actions


async def test_threshold_is_enforced_server_side(client: AsyncClient, outbox: Outbox) -> None:
    h = await login(client, outbox, "threshold@example.com")
    uid = await setup_user(client, h, threshold=0)
    await seed()
    outcome = await match(uid)
    assert outcome.status == "done" and outcome.scored == 3

    async with get_sessionmaker()() as db:
        scores = {m.job_id: m.overall_score for m in (await db.execute(select(JobMatch))).scalars()}
    good_score, medium_score = max(scores.values()), min(scores.values())
    assert good_score > medium_score

    # Threshold 0: both distinct jobs (the duplicate listing is collapsed).
    page = (await client.get(J)).json()
    assert page["total"] == 2
    assert page["items"][0]["match"]["overall_score"] == good_score
    assert page["items"][0]["excerpt"] and page["items"][0]["has_description"]

    # Raise the threshold between the two: the weaker job disappears from every view.
    r = await client.put(
        P, json={"criteria": criteria(), "minimum_match_score": medium_score + 1}, headers=h
    )
    assert r.status_code == 200
    page = (await client.get(J)).json()
    assert page["total"] == 1 and all(
        i["match"]["overall_score"] >= medium_score + 1 for i in page["items"]
    )
    hidden_id = next(j for j, s in scores.items() if s == medium_score)
    assert (await client.get(f"{J}/{hidden_id}")).status_code == 404
    assert (
        await client.put(f"{J}/{hidden_id}/review", json={"decision": "shortlisted"}, headers=h)
    ).status_code == 404
    summary = (await client.get(f"{J}/summary")).json()
    assert summary["counts"]["to_review"] == 1 and summary["hidden_below_threshold"] >= 1
    assert summary["top_matches"][0]["match"]["overall_score"] >= medium_score + 1

    # Lowering it again brings the job back immediately (no re-scoring).
    await client.put(P, json={"criteria": criteria(), "minimum_match_score": 0}, headers=h)
    assert (await client.get(J)).json()["total"] == 2


async def test_review_actions_and_detail(client: AsyncClient, outbox: Outbox) -> None:
    h = await login(client, outbox, "review@example.com")
    uid = await setup_user(client, h, threshold=0)
    await seed()
    await match(uid)
    items = (await client.get(J)).json()["items"]
    first, second = items[0]["id"], items[1]["id"]

    detail = (await client.get(f"{J}/{first}")).json()
    assert detail["description"] and "<" not in detail["description"]
    assert detail["match"]["dimension_scores"]["skills"]["label"] == "Skills"
    assert detail["source"].startswith("Hugging Face") or detail["source"] == "test:fake"

    r = await client.put(f"{J}/{first}/review", json={"decision": "shortlisted"}, headers=h)
    assert r.status_code == 200 and r.json()["review_decision"] == "shortlisted"
    r = await client.put(f"{J}/{second}/review", json={"decision": "rejected"}, headers=h)
    assert r.status_code == 200
    # The duplicate copy of the shortlisted job doesn't reappear in "to review".
    assert (await client.get(J)).json()["total"] == 0
    assert (await client.get(J, params={"view": "shortlisted"})).json()["total"] == 1
    assert (await client.get(J, params={"view": "rejected"})).json()["total"] == 1

    r = await client.put(f"{J}/{first}/review", json={"decision": "selected"}, headers=h)
    assert r.json()["review_decision"] == "selected"
    assert (
        await client.put(
            f"{J}/{first}/review", json={"decision": "approved_for_preparation"}, headers=h
        )
    ).status_code == 422
    # Selected jobs stay reachable and listed even if the threshold moves above them.
    await client.put(P, json={"criteria": criteria(), "minimum_match_score": 100}, headers=h)
    assert (await client.get(f"{J}/{first}")).status_code == 200
    assert (await client.get(J, params={"view": "selected"})).json()["total"] == 1

    await client.put(P, json={"criteria": criteria(), "minimum_match_score": 0}, headers=h)
    assert (await client.delete(f"{J}/{second}/review", headers=h)).status_code == 204
    assert (await client.get(J)).json()["total"] == 1


async def test_resume_change_invalidates_matches(
    client: AsyncClient, outbox: Outbox, discovery_queue: DiscoveryQueue
) -> None:
    h = await login(client, outbox, "rescore@example.com")
    uid = await setup_user(client, h, threshold=0)
    await seed()
    await match(uid)
    assert (await client.get(J)).json()["total"] == 2

    # Activate a different approved resume (confirmed): old matches are hidden at once.
    resumes = (await client.get("/api/v1/resumes")).json()
    r = await client.post(f"/api/v1/resumes/{resumes[0]['id']}/new-version", headers=h)
    new_id = r.json()["id"]
    r = await client.post(f"/api/v1/resumes/{new_id}/approve", json={}, headers=h)
    assert r.json()["code"] == "confirmation_required"
    r = await client.post(
        f"/api/v1/resumes/{new_id}/approve", json={"confirm_workflow_reset": True}, headers=h
    )
    assert r.status_code == 200
    assert discovery_queue.calls[-1] == (uid, False, True)
    assert (await client.get(J)).json()["total"] == 0
    summary = (await client.get(f"{J}/summary")).json()
    assert summary["matching_status"] == "in_progress"

    await match(uid)
    assert (await client.get(J)).json()["total"] == 2
    assert (await client.get(f"{J}/summary")).json()["matching_status"] == "ready"
    async with get_sessionmaker()() as db:
        cycles = {m.match_cycle for m in (await db.execute(select(JobMatch))).scalars()}
        assert len(cycles) == 1  # previous cycle's rows deleted


async def test_users_are_isolated(client_factory, outbox: Outbox) -> None:  # type: ignore[no-untyped-def]
    a, b = client_factory(), client_factory()
    async with a, b:
        ha = await login(a, outbox, "alice@example.com")
        hb = await login(b, outbox, "bob@example.com")
        uid_a = await setup_user(a, ha, threshold=0)
        await setup_user(b, hb, threshold=0)
        await seed()
        await match(uid_a)
        job_id = (await a.get(J)).json()["items"][0]["id"]
        assert (await b.get(J)).json()["total"] == 0  # bob's matching hasn't run
        assert (await b.get(f"{J}/{job_id}")).status_code == 404
        r = await b.put(f"{J}/{job_id}/review", json={"decision": "rejected"}, headers=hb)
        assert r.status_code == 404


async def test_incremental_run_scores_only_new_jobs(client: AsyncClient, outbox: Outbox) -> None:
    h = await login(client, outbox, "incremental@example.com")
    uid = await setup_user(client, h, threshold=0)
    await seed()
    assert (await match(uid)).scored == 3
    assert (await match(uid, full=False)).scored == 0
    d = Demand((UserDemand.from_criteria(JobCriteria.model_validate(criteria())),))
    await import_rows([row(url="https://jobs.example.com/new", title="Backend Engineer")], d)
    assert (await match(uid, full=False)).scored == 1


async def test_matching_waits_for_active_resume(client: AsyncClient, outbox: Outbox) -> None:
    h = await login(client, outbox, "noresume@example.com")
    r = await client.put(P, json={"criteria": criteria(), "minimum_match_score": 50}, headers=h)
    assert r.json()["matching_status"] == "needs_resume"
    uid = (await client.get("/api/v1/users/me")).json()["id"]
    assert (await match(uid)).status == "needs_resume"


async def test_concurrent_run_is_skipped(client: AsyncClient, outbox: Outbox) -> None:
    from sqlalchemy import update

    from app.models.mixins import utcnow

    h = await login(client, outbox, "busy@example.com")
    uid = await setup_user(client, h)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(JobPreference)
            .where(JobPreference.user_id == uuid.UUID(uid))
            .values(matching_started_at=utcnow())
        )
        await db.commit()
    assert (await match(uid)).status == "busy"


async def test_discover_now_requires_prefs_and_is_rate_limited(
    client: AsyncClient, outbox: Outbox, discovery_queue: DiscoveryQueue
) -> None:
    h = await login(client, outbox, "now@example.com")
    r = await client.post(f"{J}/discover", headers=h)
    assert r.status_code == 409 and r.json()["code"] == "not_configured"
    uid = await setup_user(client, h)
    r = await client.post(f"{J}/discover", headers=h)
    assert r.status_code == 202
    assert discovery_queue.calls[-1] == (uid, True, False)
    r = await client.post(f"{J}/discover", headers=h)
    assert r.status_code == 429 and r.json()["code"] == "cooldown"


async def test_decision_model_scores_from_job_description(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, fake_llm
) -> None:
    from app.config import get_settings
    from app.models import LLMRun
    from app.services.llm_service import LLMCallError
    from app.services.match_scoring import score_matches

    h = await login(client, outbox, "aiscore@example.com")
    uid = await setup_user(client, h, threshold=0)
    await seed()

    model = fake_llm(result={"fit_score": 100})
    outcome = await match(uid)
    assert outcome.ai_score  # best matches queued for the decision model
    before = {m["id"]: m["match"]["overall_score"] for m in (await client.get(J)).json()["items"]}

    async with get_sessionmaker()() as db:
        scored = await score_matches(db, get_settings(), uuid.UUID(uid), outcome.ai_score)
    assert scored == len(outcome.ai_score)
    sent = [c[1].content for c in model.calls]
    # The full listing is what the model judges; contact details are never sent.
    assert any("Backend role using Java, Spring Boot" in m for m in sent)
    assert all("<job>" in m and "<candidate_resume>" in m for m in sent)
    assert not any("jane.doe@example.com" in m or "Jane Doe" in m for m in sent)

    items = (await client.get(J)).json()["items"]
    for item in items:
        m = item["match"]
        assert m["dimension_scores"]["ai_fit"]["score"] == 100
        assert m["scoring_model"].startswith("openai:test-model/match_scoring@")
        assert m["overall_score"] >= before[item["id"]]  # a perfect AI fit only raises it

    # Already-scored matches aren't sent again.
    again = fake_llm(result={"fit_score": 0})
    async with get_sessionmaker()() as db:
        assert await score_matches(db, get_settings(), uuid.UUID(uid), outcome.ai_score) == 0
    assert again.calls == []

    # Provider errors stop the run; the rule-based score stands.
    fake_llm(error=LLMCallError("down"))
    async with get_sessionmaker()() as db:
        m = (await db.execute(select(JobMatch).limit(1))).scalar_one()
        m.scoring_model = None
        await db.commit()
        assert await score_matches(db, get_settings(), uuid.UUID(uid), [m.id]) == 0
        runs = (await db.execute(select(LLMRun))).scalars().all()
        assert all(r.task == "match_scoring" for r in runs)
        assert any(r.status == "failed" for r in runs)


async def test_scoring_version_change_rescores_in_place(
    client: AsyncClient, outbox: Outbox
) -> None:
    from sqlalchemy import update

    from app.services.matching_service import users_needing_rescore

    h = await login(client, outbox, "version@example.com")
    uid = await setup_user(client, h, threshold=0)
    await seed()
    await match(uid)
    async with get_sessionmaker()() as db:
        await db.execute(update(JobMatch).values(scoring_version="deterministic@v0"))
        await db.execute(
            update(JobPreference).values(
                updated_at=JobPreference.updated_at - text("interval '1 hour'")
            )
        )
        await db.commit()
        assert await users_needing_rescore(db) == [uuid.UUID(uid)]
    # Old scores stay visible until the re-score replaces them.
    assert (await client.get(J)).json()["total"] == 2
    assert (await match(uid)).scored == 3
    async with get_sessionmaker()() as db:
        assert await users_needing_rescore(db) == []


async def test_candidate_cap_applies_to_relevant_jobs_only(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, monkeypatch
) -> None:
    """The catalog holds every user's listings; newer irrelevant ones mustn't crowd out a
    relevant older one (the cap counts this user's candidates, not all recent jobs)."""
    from datetime import UTC, datetime, timedelta

    from app.config import get_settings

    h = await login(client, outbox, "cap@example.com")
    uid = await setup_user(client, h, threshold=0)
    mine = UserDemand.from_criteria(JobCriteria.model_validate(criteria()))
    other = UserDemand.from_criteria(
        JobCriteria.model_validate(
            criteria(desired_titles=["Registered Nurse"], required_skills=[])
        )
    )
    now = datetime.now(UTC).replace(tzinfo=None)
    rows = [
        row(title="Registered Nurse", company=f"Clinic {i}", posted_at=now - timedelta(minutes=i))
        for i in range(6)
    ]
    rows.append(
        row(title="Backend Engineer", company="Older Co", posted_at=now - timedelta(days=2))
    )
    await import_rows(rows, Demand((mine, other)))
    monkeypatch.setattr(get_settings(), "match_max_candidates", 3)
    assert (await match(uid)).scored == 1
    items = (await client.get(J)).json()["items"]
    assert [i["company"] for i in items] == ["Older Co"]
