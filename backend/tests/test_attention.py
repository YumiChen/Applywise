"""Applications waiting for the user: list marker, dashboard feed and notifications."""

import pytest
from httpx import AsyncClient

from app.models import Application, BrowserSession
from app.services.attention import Action, action_required
from tests.conftest import FakeBrowserProvider, Outbox
from tests.test_applications import A, _ready_user, _select
from tests.test_browser_sessions import REPORT, _advance, _post


def _session(**values: object) -> BrowserSession:
    return BrowserSession(**{"status": "active", "control": "waiting", "error": None, **values})


@pytest.mark.parametrize(
    ("status", "cover_letter", "session", "expected"),
    [
        ("tailoring", None, None, None),
        ("resume_review", None, None, Action.REVIEW_RESUME),
        ("tailoring_failed", None, None, Action.TAILORING_FAILED),
        ("ready", None, None, None),
        ("filling", None, _session(control="ai"), None),
        ("filling", None, _session(control="user", outcome="needs_sign_in"), None),
        ("filling", None, _session(outcome="needs_sign_in"), Action.SIGN_IN),
        ("filling", None, _session(outcome="needs_user"), Action.AGENT_NEEDS_YOU),
        ("filling", None, _session(outcome="no_form"), Action.AGENT_NEEDS_YOU),
        ("filling", None, _session(outcome=None, error="Too long"), Action.AGENT_STOPPED),
        ("filling", "generating", _session(outcome="needs_cover_letter"), None),
        ("filling", "review", _session(outcome="needs_cover_letter"), Action.REVIEW_COVER_LETTER),
        ("filling", "failed", _session(outcome="needs_cover_letter"), Action.FIX_COVER_LETTER),
        ("form_filled", None, _session(outcome="form_filled"), Action.REVIEW_FORM),
        ("form_filled", None, _session(control="user", outcome="form_filled"), None),
        ("form_filled", None, None, Action.REVIEW_FORM),
        ("filling", None, _session(status="ended", outcome="needs_user"), None),
        ("submitted", None, None, None),
        ("cancelled", "review", None, None),
    ],
)
def test_action_required(  # type: ignore[no-untyped-def]
    status, cover_letter, session, expected
) -> None:
    app = Application(status=status, cover_letter_status=cover_letter)
    assert action_required(app, session) == expected


async def test_attention_follows_the_application(  # type: ignore[no-untyped-def]
    client: AsyncClient, outbox: Outbox, redis, fake_browser: FakeBrowserProvider
) -> None:
    h, _, job_id = await _ready_user(client, outbox, "attention@example.com")
    app_id = (await _select(client, h, job_id))["application"]["id"]

    async def listed() -> str | None:
        return next(a for a in (await client.get(A)).json() if a["id"] == app_id)["action_required"]

    async def feed() -> list[tuple[str, str]]:
        r = await client.get(f"{A}/attention")
        assert r.status_code == 200, r.text
        return [(x["application_id"], x["action"]) for x in r.json()]

    assert await listed() == "review_resume"
    assert await feed() == [(app_id, "review_resume")]
    assert (await client.get(f"{A}/{app_id}")).json()["action_required"] == "review_resume"

    await client.post(f"{A}/{app_id}/resume/approve", json={}, headers=h)
    assert await listed() is None and await feed() == []

    sid = (await _post(client, h, app_id, "start")).json()["browser"]["id"]
    await _advance(fake_browser, redis, sid)
    assert await feed() == []  # the AI is working
    fake_browser.finish("run-1", {**REPORT, "outcome": "needs_sign_in", "message": "Sign in."})
    await _advance(fake_browser, redis, sid)
    assert await listed() == "sign_in"
    item = (await client.get(f"{A}/attention")).json()[0]
    assert item["job_title"] and item["since"]

    await _post(client, h, app_id, "take-control")
    assert await feed() == []  # the user is on it
    await _post(client, h, app_id, "hand-back")
    await _advance(fake_browser, redis, sid)
    fake_browser.finish("run-2", REPORT)
    await _advance(fake_browser, redis, sid)
    assert await feed() == [(app_id, "review_form")]

    # Closing the browser loses the form: the application is ready to fill in again.
    await _post(client, h, app_id, "stop")
    assert await listed() is None and await feed() == []
