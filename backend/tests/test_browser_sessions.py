import json
import uuid
from datetime import timedelta

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import text, update

from app.config import get_settings
from app.database import get_sessionmaker
from app.models import BrowserSession
from app.models.mixins import utcnow
from app.services.browser.browser_use_cloud import BrowserUseCloudProvider
from app.services.browser.provider import BrowserProviderError
from app.services.browser.session_service import advance_session, reconcile, stop_at_provider
from tests.conftest import BrowserQueue, FakeBrowserProvider, Outbox
from tests.test_applications import A, _ready_user, _select

REPORT = {
    "outcome": "form_filled",
    "message": "Filled every field and stopped before the Submit button.",
    "filled_fields": ["Full name", "Email"],
    "unanswered_questions": [{"label": "Salary expectation", "required": True}],
}


async def _ready_app(client: AsyncClient, outbox: Outbox, email: str) -> tuple[dict, str]:
    """An application whose tailored resume is approved (manual path, no LLM)."""
    h, _, job_id = await _ready_user(client, outbox, email)
    app_id = (await _select(client, h, job_id))["application"]["id"]
    r = await client.post(f"{A}/{app_id}/resume/approve", json={}, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "ready", r.text
    return h, app_id


async def _advance(fake: FakeBrowserProvider, redis, sid: str) -> bool:  # type: ignore[no-untyped-def]
    async with get_sessionmaker()() as db:
        return await advance_session(db, get_settings(), fake, redis, uuid.UUID(sid))


async def _app(client: AsyncClient, app_id: str) -> dict:
    r = await client.get(f"{A}/{app_id}")
    assert r.status_code == 200, r.text
    return r.json()


async def _post(client: AsyncClient, h: dict, app_id: str, action: str, body: dict | None = None):  # type: ignore[no-untyped-def]
    return await client.post(f"{A}/{app_id}/browser/{action}", json=body or {}, headers=h)


async def test_fill_take_control_hand_back_and_stop(  # type: ignore[no-untyped-def]
    client: AsyncClient,
    outbox: Outbox,
    redis,
    fake_browser: FakeBrowserProvider,
    browser_queue: BrowserQueue,
) -> None:
    h, app_id = await _ready_app(client, outbox, "browser@example.com")
    r = await client.put(
        "/api/v1/application-answers",
        json={
            "answers": [
                {"question_key": "requires_sponsorship", "answer": "No"},
                {"question_key": "gender_identity", "answer": "Woman", "share_policy": "always"},
            ]
        },
        headers=h,
    )
    assert r.status_code == 200, r.text

    r = await _post(client, h, app_id, "start")
    assert r.status_code == 200, r.text
    app = r.json()
    assert app["status"] == "filling"
    assert app["browser"]["control"] == "resuming"
    sid = app["browser"]["id"]
    assert browser_queue.advance == [sid]
    # One open browser per application.
    assert (await _post(client, h, app_id, "start")).json()["code"] == "invalid_state"

    # The worker starts the agent's run.
    assert await _advance(fake_browser, redis, sid) is True
    task = fake_browser.created[0]["task"]
    assert "jobs.example.com" in task and "NEVER submit" in task
    assert "jane.doe@example.com" in task and "sponsorship" in task
    assert "Woman" not in task and "Gender" not in task  # protected answers are never sent
    assert fake_browser.created[0]["schema"]["properties"]["outcome"]
    assert await _advance(fake_browser, redis, sid) is True  # follows the run: Live View ready
    app = await _app(client, app_id)
    assert app["browser"]["control"] == "ai" and app["browser"]["live_view_available"]

    # The Live View URL is a credential: only in Redis (encrypted), served to the owner only.
    raw = await redis.get(f"browser:live:{sid}")
    assert raw and FakeBrowserProvider.LIVE_URL not in raw
    async with get_sessionmaker()() as db:
        dump = json.dumps(
            [list(r) for r in (await db.execute(text("SELECT * FROM job_events"))).all()]
            + [list(r) for r in (await db.execute(text("SELECT * FROM browser_sessions"))).all()],
            default=str,
        )
    assert "secret-token" not in dump
    r = await _post(client, h, app_id, "live-view")
    assert r.status_code == 200
    assert r.json()["url"] == FakeBrowserProvider.LIVE_URL
    assert r.json()["interactive"] is False
    assert r.headers["cache-control"] == "no-store"

    # Taking control cancels the agent's run; the AI never acts while the user is in control.
    r = await _post(client, h, app_id, "take-control")
    assert r.json()["browser"]["control"] == "user"
    assert fake_browser.cancelled == ["run-1"]
    assert await _advance(fake_browser, redis, sid) is False  # run cancelled: nothing to follow
    assert await _advance(fake_browser, redis, sid) is False
    assert len(fake_browser.created) == 1
    assert (await _post(client, h, app_id, "live-view")).json()["interactive"] is True

    r = await _post(client, h, app_id, "mark-filled")
    assert r.json()["status"] == "form_filled"

    # Hand back with a note: a follow-up run in the same browser session.
    r = await _post(client, h, app_id, "hand-back", {"note": "Use my GitHub link too"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "filling" and r.json()["browser"]["control"] == "resuming"
    assert await _advance(fake_browser, redis, sid) is True
    assert fake_browser.created[1]["session_id"] == "sess-1"
    assert "Use my GitHub link too" in fake_browser.created[1]["task"]

    fake_browser.finish("run-2", REPORT)
    assert await _advance(fake_browser, redis, sid) is False
    app = await _app(client, app_id)
    assert app["status"] == "form_filled"
    b = app["browser"]
    assert b["control"] == "waiting" and b["outcome"] == "form_filled"
    assert b["unanswered_questions"][0]["label"] == "Salary expectation"
    assert b["filled_fields"] == ["Full name", "Email"]
    # Agent (model) cost per run, plus the browser's time and proxy traffic per session.
    assert b["agent_cost_usd"] == pytest.approx(0.5)
    assert b["browser_cost_usd"] == pytest.approx(0.05)
    assert b["proxy_cost_usd"] == pytest.approx(0.02)
    assert b["cost_usd"] == pytest.approx(0.57)
    assert b["live_until"]

    # Stop: the application returns to ready; the provider browser is closed after commit.
    r = await _post(client, h, app_id, "stop")
    assert r.json()["status"] == "ready"
    assert r.json()["browser"]["status"] == "ended"
    assert browser_queue.stop == [sid]
    async with get_sessionmaker()() as db:
        assert await stop_at_provider(db, fake_browser, redis, uuid.UUID(sid)) is True
    assert fake_browser.ended == [("sess-1", "br-1")]
    assert await redis.get(f"browser:live:{sid}") is None
    assert (await _post(client, h, app_id, "live-view")).json()["code"] == "no_browser"

    events = [e["event_type"] for e in (await client.get(f"{A}/{app_id}/events")).json()]
    assert events[events.index("browser.started") :] == [
        "browser.started",
        "browser.agent_started",
        "browser.live_view_ready",
        "browser.user_took_control",
        "browser.marked_filled",
        "browser.handed_back",
        "browser.resumed",
        "browser.agent_started",
        "browser.agent_stopped",
        "browser.form_filled",
        "browser.ended",
    ]


async def test_needs_user_and_failed_runs_wait_for_the_user(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, redis, fake_browser: FakeBrowserProvider
) -> None:
    h, app_id = await _ready_app(client, outbox, "needs@example.com")
    sid = (await _post(client, h, app_id, "start")).json()["browser"]["id"]
    await _advance(fake_browser, redis, sid)
    fake_browser.finish("run-1", {**REPORT, "outcome": "needs_user", "message": "Upload needed"})
    await _advance(fake_browser, redis, sid)
    app = await _app(client, app_id)
    assert app["status"] == "filling"
    assert app["browser"]["control"] == "waiting" and app["browser"]["message"] == "Upload needed"
    assert app["browser"]["outcome"] == "needs_user"

    await _post(client, h, app_id, "hand-back")
    await _advance(fake_browser, redis, sid)
    fake_browser.finish("run-2", None, status="failed")
    await _advance(fake_browser, redis, sid)
    app = await _app(client, app_id)
    assert app["status"] == "filling" and app["browser"]["status"] == "active"
    assert app["browser"]["control"] == "waiting" and "couldn't finish" in app["browser"]["error"]
    # The user can finish the form themselves.
    assert (await _post(client, h, app_id, "mark-filled")).json()["status"] == "form_filled"


async def test_run_started_while_user_takes_over_is_cancelled(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, redis, fake_browser: FakeBrowserProvider
) -> None:
    h, app_id = await _ready_app(client, outbox, "race@example.com")
    sid = (await _post(client, h, app_id, "start")).json()["browser"]["id"]
    original = fake_browser.create_run

    async def create_then_user_takes_over(**kw):  # type: ignore[no-untyped-def]
        started = await original(**kw)
        r = await _post(client, h, app_id, "take-control")
        assert r.json()["browser"]["control"] == "user"
        return started

    fake_browser.create_run = create_then_user_takes_over  # type: ignore[method-assign]
    assert await _advance(fake_browser, redis, sid) is True
    assert (await _app(client, app_id))["browser"]["control"] == "user"
    assert await _advance(fake_browser, redis, sid) is True  # sees the run and cancels it
    assert fake_browser.cancelled == ["run-1"]
    assert await _advance(fake_browser, redis, sid) is False  # stopped: nothing to follow
    assert len(fake_browser.created) == 1


async def test_start_failure_and_disabled(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, redis, fake_browser: FakeBrowserProvider
) -> None:
    h, app_id = await _ready_app(client, outbox, "fail@example.com")
    sid = (await _post(client, h, app_id, "start")).json()["browser"]["id"]
    fake_browser.create_error = BrowserProviderError("Out of credits.", status=402)
    assert await _advance(fake_browser, redis, sid) is False
    app = await _app(client, app_id)
    assert app["status"] == "ready" and app["browser"]["status"] == "ended"
    assert app["browser"]["error"] == "Out of credits."
    assert app["browser"]["end_reason"] == "start_failed"


async def test_browser_disabled_without_provider(client: AsyncClient, outbox: Outbox) -> None:
    h, app_id = await _ready_app(client, outbox, "nobrowser@example.com")
    assert (await _app(client, app_id))["browser_automation_enabled"] is False
    r = await _post(client, h, app_id, "start")
    assert r.status_code == 409 and r.json()["code"] == "browser_disabled"


async def test_cancelling_the_application_closes_the_browser(  # type: ignore[no-untyped-def]
    client: AsyncClient,
    outbox: Outbox,
    redis,
    fake_browser: FakeBrowserProvider,
    browser_queue: BrowserQueue,
) -> None:
    h, app_id = await _ready_app(client, outbox, "cancelb@example.com")
    sid = (await _post(client, h, app_id, "start")).json()["browser"]["id"]
    await _advance(fake_browser, redis, sid)
    r = await client.post(f"{A}/{app_id}/cancel", headers=h)
    assert r.json()["status"] == "cancelled"
    assert r.json()["browser"]["status"] == "ended"
    assert browser_queue.stop == [sid]
    # Other users can't see or drive it.
    h2 = (await _ready_user(client, outbox, "other@example.com"))[0]
    assert (await _post(client, h2, app_id, "take-control")).status_code == 404
    assert (await _post(client, h2, app_id, "live-view")).status_code == 404


async def test_reconcile_expires_idle_and_finds_lost_sessions(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, redis, fake_browser: FakeBrowserProvider
) -> None:
    h, app_id = await _ready_app(client, outbox, "reconcile@example.com")
    sid = (await _post(client, h, app_id, "start")).json()["browser"]["id"]
    await _advance(fake_browser, redis, sid)
    old = utcnow() - timedelta(minutes=5)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(BrowserSession)
            .where(BrowserSession.id == uuid.UUID(sid))
            .values(last_polled_at=old)
        )
        await db.commit()
        result = await reconcile(db, get_settings())
    assert result.to_advance == [uuid.UUID(sid)] and not result.ended

    await _post(client, h, app_id, "take-control")
    await _advance(fake_browser, redis, sid)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(BrowserSession).where(BrowserSession.id == uuid.UUID(sid)).values(live_until=old)
        )
        await db.commit()
        result = await reconcile(db, get_settings())
    assert result.ended == [uuid.UUID(sid)]
    app = await _app(client, app_id)
    assert app["status"] == "ready" and app["browser"]["end_reason"] == "expired"


async def test_event_stream(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, monkeypatch: pytest.MonkeyPatch, fake_browser
) -> None:
    from app.api import applications

    monkeypatch.setattr(applications, "STREAM_MAX_S", 0.3)
    monkeypatch.setattr(applications, "STREAM_POLL_S", 0.05)
    h, app_id = await _ready_app(client, outbox, "stream@example.com")
    await _post(client, h, app_id, "start")
    r = await client.get(f"{A}/{app_id}/stream")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "event: job_event" in r.text and '"event_type":"browser.started"' in r.text
    last = max(e["id"] for e in (await client.get(f"{A}/{app_id}/events")).json())
    r = await client.get(f"{A}/{app_id}/stream", headers={"Last-Event-ID": str(last)})
    assert "event: job_event" not in r.text


# --- Browser Use Cloud client ----------------------------------------------------------------


def _provider(handler, **settings_kw) -> BrowserUseCloudProvider:  # type: ignore[no-untyped-def]
    from pydantic import SecretStr

    settings = get_settings().model_copy(
        update={"browser_use_api_key": SecretStr("bu_test"), **settings_kw}
    )
    return BrowserUseCloudProvider(settings, transport=httpx.MockTransport(handler))


async def test_browser_use_cloud_requests() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path.endswith("/runs"):
            return httpx.Response(200, json={"id": "r1", "status": "queued", "sessionId": "s1"})
        if path.endswith("/status"):
            return httpx.Response(200, json={"status": "dispatching"})
        if path.endswith("/events"):
            return httpx.Response(
                200,
                json={
                    "events": [{"type": "browser.ready", "data": {"live_view_url": "https://x"}}],
                    "hasMore": False,
                    "nextAfter": 7,
                },
            )
        if path.endswith("/sessions/s1/cost"):
            return httpx.Response(200, json={"browserCostUsd": "0.031", "proxyCostUsd": "0.004"})
        if path.endswith("/runs/r1"):
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "output": {"outcome": "no_form"},
                    "totalCostUsd": "0.12",
                },
            )
        return httpx.Response(404)

    p = _provider(handler, browser_use_model="bu-4.0", browser_use_proxy_country="CA")
    await p.create_run(
        task="t", session_id=None, output_schema={}, keep_alive_s=900, max_cost_usd=2
    )
    # The proxy country is chosen when the session's browser is created (first run only).
    assert json.loads(seen[0].content)["browserSettings"] == {"proxyCountryCode": "ca"}
    seen.clear()
    started = await p.create_run(
        task="t",
        session_id="s0",
        output_schema={"type": "object"},
        keep_alive_s=900,
        max_cost_usd=2,
    )
    assert started.run_id == "r1" and started.session_id == "s1"
    body = json.loads(seen[0].content)
    assert seen[0].url == httpx.URL("https://api.browser-use.com/api/v4/runs")
    assert seen[0].headers["X-Browser-Use-API-Key"] == "bu_test"
    assert body == {
        "task": "t",
        "keepAlive": 900,
        "outputSchema": {"type": "object"},
        "maxCostUsd": 2,
        "model": "bu-4.0",
        "sessionId": "s0",
    }
    assert await p.run_status("r1") == "pending"
    page = await p.run_events("r1", 0)
    assert page.next_after == 7 and page.events[0].data["live_view_url"] == "https://x"
    result = await p.get_run("r1")
    assert result.status == "completed" and result.cost_usd == pytest.approx(0.12)
    cost = await p.session_cost("s1")
    assert cost is not None
    assert (cost.browser_usd, cost.proxy_usd) == (pytest.approx(0.031), pytest.approx(0.004))
    await p.end_session("gone", None)  # 404 counts as already stopped
    # "none" turns the proxy off.
    seen.clear()
    off = _provider(handler, browser_use_proxy_country="none")
    await off.create_run(
        task="t", session_id=None, output_schema={}, keep_alive_s=900, max_cost_usd=2
    )
    assert json.loads(seen[0].content)["browserSettings"] == {"proxyCountryCode": None}


@pytest.mark.parametrize(
    ("status", "retryable", "message"),
    [(402, False, "out of credits"), (429, True, "busy"), (503, True, "unavailable")],
)
async def test_browser_use_cloud_errors(status: int, retryable: bool, message: str) -> None:
    p = _provider(lambda _r: httpx.Response(status, json={"detail": "x"}))
    with pytest.raises(BrowserProviderError) as err:
        await p.run_status("r1")
    assert err.value.retryable is retryable and message in str(err.value)


async def test_one_polling_chain_per_session(redis) -> None:  # type: ignore[no-untyped-def]
    from app.workers.tasks import _keep_chain

    first = await _keep_chain(redis, "s1", None, 30)
    assert first
    assert await _keep_chain(redis, "s1", None, 30) is None  # a second dispatch doesn't fork
    assert await _keep_chain(redis, "s1", first, 30) == first  # the owner continues
    await redis.delete("browser:chain:s1")  # owner died (key expired)
    assert await _keep_chain(redis, "s1", None, 30) not in (None, first)


async def test_browser_closed_by_provider_ends_session(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, redis, fake_browser: FakeBrowserProvider
) -> None:
    """Browser Use stops idle browsers (~2 min on its free plan, or when out of credits): the
    Live View would say "Waiting for the browser connection" forever."""
    h, app_id = await _ready_app(client, outbox, "stopped@example.com")
    sid = (await _post(client, h, app_id, "start")).json()["browser"]["id"]
    await _advance(fake_browser, redis, sid)
    fake_browser.finish("run-1", {"outcome": "needs_user", "message": "Your turn."})
    await _advance(fake_browser, redis, sid)
    assert (await _post(client, h, app_id, "live-view")).status_code == 200

    # Can't tell (provider error): keep the session.
    fake_browser.browser_running = None
    assert (await _post(client, h, app_id, "live-view")).status_code == 200

    fake_browser.browser_running = False
    async with get_sessionmaker()() as db:
        row = await db.get(BrowserSession, uuid.UUID(sid))
        assert row is not None and row.provider_browser_id == "br-1"  # kept across the re-lock
    r = await _post(client, h, app_id, "live-view")
    assert r.status_code == 410 and r.json()["code"] == "browser_stopped"
    app = await _app(client, app_id)
    assert app["status"] == "ready"
    assert app["browser"]["status"] == "ended" and app["browser"]["end_reason"] == "browser_stopped"
    assert "Browser Use closed the browser" in app["browser"]["error"]


async def test_reconcile_ends_sessions_whose_browser_stopped(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, redis, fake_browser: FakeBrowserProvider
) -> None:
    h, app_id = await _ready_app(client, outbox, "stopped2@example.com")
    sid = (await _post(client, h, app_id, "start")).json()["browser"]["id"]
    await _advance(fake_browser, redis, sid)
    fake_browser.browser_running = False
    async with get_sessionmaker()() as db:
        # The AI is still running: never ended on a browser check.
        assert (await reconcile(db, get_settings(), fake_browser)).ended == []
    fake_browser.finish("run-1", {"outcome": "needs_user", "message": "Your turn."})
    await _advance(fake_browser, redis, sid)
    async with get_sessionmaker()() as db:
        assert (await reconcile(db, get_settings(), fake_browser)).ended == [uuid.UUID(sid)]
    assert (await _app(client, app_id))["browser"]["end_reason"] == "browser_stopped"


async def test_http_browser_alive() -> None:
    answers = {
        "/api/v4/browsers/a": httpx.Response(200, json={"id": "a", "status": "active"}),
        "/api/v4/browsers/s": httpx.Response(200, json={"id": "s", "status": "stopped"}),
        "/api/v4/browsers/x": httpx.Response(404, json={"detail": "not found"}),
        "/api/v4/browsers/e": httpx.Response(500, json={}),
    }
    provider = _provider(lambda r: answers[r.url.path])
    assert await provider.browser_alive("a") is True
    assert await provider.browser_alive("s") is False
    assert await provider.browser_alive("x") is False
    assert await provider.browser_alive("e") is None


@pytest.mark.parametrize(
    ("outcome", "message"),
    [
        ("needs_sign_in", "Workday asks you to create an account."),
        # Reported as a generic "needs_user": recognised from the message.
        ("needs_user", "The site requires you to sign in before applying."),
    ],
)
async def test_sign_in_wall_asks_the_user_to_sign_in(  # type: ignore[no-untyped-def]
    client: AsyncClient,
    outbox: Outbox,
    redis,
    fake_browser: FakeBrowserProvider,
    outcome: str,
    message: str,
) -> None:
    h, app_id = await _ready_app(client, outbox, f"signin-{outcome}@example.com")
    sid = (await _post(client, h, app_id, "start")).json()["browser"]["id"]
    await _advance(fake_browser, redis, sid)
    assert "needs_sign_in" in fake_browser.created[-1]["task"]
    fake_browser.finish("run-1", {**REPORT, "outcome": outcome, "message": message})
    await _advance(fake_browser, redis, sid)
    app = await _app(client, app_id)
    assert app["status"] == "filling"
    assert app["browser"]["control"] == "waiting"
    assert app["browser"]["outcome"] == "needs_sign_in"

    # The user signs in themselves, then hands back; the AI carries on.
    await _post(client, h, app_id, "take-control")
    assert (await _app(client, app_id))["browser"]["outcome"] == "needs_sign_in"
    await _post(client, h, app_id, "hand-back")
    await _advance(fake_browser, redis, sid)
    app = await _app(client, app_id)
    assert app["browser"]["control"] == "ai" and app["browser"]["outcome"] is None
    assert "dealt with it" in fake_browser.created[-1]["task"]
