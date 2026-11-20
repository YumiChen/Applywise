from datetime import timedelta

from httpx import AsyncClient
from sqlalchemy import select, update

from app.database import get_sessionmaker
from app.models import AuditEvent, MagicLinkToken, User, UserSession
from app.models.mixins import utcnow
from app.utils.security import hash_magic_token
from tests.conftest import Outbox, login

ML = "/api/v1/auth/magic-link"
VERIFY = "/api/v1/auth/verify"


async def test_full_login_flow_creates_user_and_session(
    client: AsyncClient, outbox: Outbox
) -> None:
    r = await client.post(ML, json={"email": "Alice@Example.com"})
    assert r.status_code == 202
    token = outbox.last_token_for("alice@example.com")

    r = await client.post(VERIFY, json={"token": token})
    assert r.status_code == 200
    assert r.json()["email"] == "alice@example.com"
    assert "aw_session" in client.cookies and "aw_csrf" in client.cookies

    me = await client.get("/api/v1/users/me")
    assert me.status_code == 200 and me.json()["email"] == "alice@example.com"


async def test_session_cookie_flags(client: AsyncClient, outbox: Outbox) -> None:
    await client.post(ML, json={"email": "flags@example.com"})
    r = await client.post(VERIFY, json={"token": outbox.last_token_for("flags@example.com")})
    set_cookies = r.headers.get_list("set-cookie")
    session_cookie = next(c for c in set_cookies if c.startswith("aw_session="))
    csrf_cookie = next(c for c in set_cookies if c.startswith("aw_csrf="))
    assert "HttpOnly" in session_cookie and "SameSite=lax" in session_cookie
    assert "HttpOnly" not in csrf_cookie


async def test_tokens_are_stored_hashed_only(client: AsyncClient, outbox: Outbox) -> None:
    await client.post(ML, json={"email": "hash@example.com"})
    token = outbox.last_token_for("hash@example.com")
    async with get_sessionmaker()() as db:
        row = (await db.execute(select(MagicLinkToken))).scalar_one()
    assert row.token_hash == hash_magic_token(token)
    assert token not in row.token_hash


async def test_magic_link_is_single_use(client: AsyncClient, outbox: Outbox) -> None:
    await client.post(ML, json={"email": "once@example.com"})
    token = outbox.last_token_for("once@example.com")
    assert (await client.post(VERIFY, json={"token": token})).status_code == 200
    r = await client.post(VERIFY, json={"token": token})
    assert r.status_code == 400
    assert "invalid or has expired" in r.json()["detail"]


async def test_expired_magic_link_rejected(client: AsyncClient, outbox: Outbox) -> None:
    await client.post(ML, json={"email": "late@example.com"})
    token = outbox.last_token_for("late@example.com")
    async with get_sessionmaker()() as db:
        await db.execute(update(MagicLinkToken).values(expires_at=utcnow() - timedelta(seconds=1)))
        await db.commit()
    assert (await client.post(VERIFY, json={"token": token})).status_code == 400


async def test_using_one_link_retires_other_outstanding_links(
    client: AsyncClient, outbox: Outbox
) -> None:
    await client.post(ML, json={"email": "multi@example.com"})
    first = outbox.last_token_for("multi@example.com")
    await client.post(ML, json={"email": "multi@example.com"})
    second = outbox.last_token_for("multi@example.com")
    assert (await client.post(VERIFY, json={"token": second})).status_code == 200
    assert (await client.post(VERIFY, json={"token": first})).status_code == 400


async def test_unknown_token_rejected(client: AsyncClient) -> None:
    r = await client.post(VERIFY, json={"token": "x" * 43})
    assert r.status_code == 400


async def test_no_email_enumeration(client: AsyncClient, outbox: Outbox) -> None:
    await login(client, outbox, "existing@example.com")
    existing = await client.post(ML, json={"email": "existing@example.com"})
    new = await client.post(ML, json={"email": "brand-new@example.com"})
    assert existing.status_code == new.status_code == 202
    assert existing.json() == new.json()


async def test_user_not_created_until_link_used(client: AsyncClient, outbox: Outbox) -> None:
    await client.post(ML, json={"email": "pending@example.com"})
    async with get_sessionmaker()() as db:
        assert (await db.execute(select(User))).first() is None


async def test_allowlist_blocks_silently(client: AsyncClient, outbox: Outbox, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "allowed_email_domains", ["corp.example"])
    blocked = await client.post(ML, json={"email": "someone@gmail.example"})
    allowed = await client.post(ML, json={"email": "me@corp.example"})
    assert blocked.status_code == allowed.status_code == 202
    assert blocked.json() == allowed.json()
    assert [to for to, _ in outbox.links] == ["me@corp.example"]


async def test_rate_limit_per_email(client: AsyncClient, outbox: Outbox, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "magic_link_limit_per_email", 2)
    for _ in range(2):
        assert (await client.post(ML, json={"email": "spam@example.com"})).status_code == 202
    r = await client.post(ML, json={"email": "spam@example.com"})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    # A different address is unaffected.
    assert (await client.post(ML, json={"email": "other@example.com"})).status_code == 202


async def test_rate_limit_per_ip(client: AsyncClient, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "magic_link_limit_per_ip", 3)
    ip_a = {"X-Forwarded-For": "203.0.113.5"}
    for i in range(3):
        assert (
            await client.post(ML, json={"email": f"u{i}@example.com"}, headers=ip_a)
        ).status_code == 202
    assert (
        await client.post(ML, json={"email": "u9@example.com"}, headers=ip_a)
    ).status_code == 429
    ip_b = {"X-Forwarded-For": "203.0.113.6"}
    assert (
        await client.post(ML, json={"email": "u9@example.com"}, headers=ip_b)
    ).status_code == 202


async def test_invalid_email_rejected(client: AsyncClient) -> None:
    assert (await client.post(ML, json={"email": "not-an-email"})).status_code == 422


async def test_cross_origin_verify_rejected(client: AsyncClient, outbox: Outbox) -> None:
    await client.post(ML, json={"email": "csrf@example.com"})
    token = outbox.last_token_for("csrf@example.com")
    r = await client.post(VERIFY, json={"token": token}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    # The token was not consumed by the rejected attempt.
    assert (await client.post(VERIFY, json={"token": token})).status_code == 200


async def test_protected_endpoint_requires_auth(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/users/me")).status_code == 401
    client.cookies.set("aw_session", "garbage-token")
    assert (await client.get("/api/v1/users/me")).status_code == 401


async def test_unsafe_requests_require_csrf_token(client: AsyncClient, outbox: Outbox) -> None:
    headers = await login(client, outbox, "csrfcheck@example.com")
    assert (await client.post("/api/v1/auth/logout")).status_code == 403
    bad = {"X-CSRF-Token": "0" * 64}
    assert (await client.post("/api/v1/auth/logout", headers=bad)).status_code == 403
    assert (await client.post("/api/v1/auth/logout", headers=headers)).status_code == 204


async def test_logout_revokes_session(client: AsyncClient, outbox: Outbox) -> None:
    headers = await login(client, outbox, "bye@example.com")
    stolen = client.cookies["aw_session"]
    assert (await client.post("/api/v1/auth/logout", headers=headers)).status_code == 204
    client.cookies.set("aw_session", stolen)
    assert (await client.get("/api/v1/users/me")).status_code == 401
    async with get_sessionmaker()() as db:
        actions = (await db.execute(select(AuditEvent.action))).scalars().all()
    assert "auth.login" in actions and "auth.logout" in actions


async def test_absolute_session_expiry(client: AsyncClient, outbox: Outbox) -> None:
    await login(client, outbox, "abs@example.com")
    async with get_sessionmaker()() as db:
        await db.execute(update(UserSession).values(expires_at=utcnow() - timedelta(seconds=1)))
        await db.commit()
    assert (await client.get("/api/v1/users/me")).status_code == 401


async def test_idle_session_expiry(client: AsyncClient, outbox: Outbox) -> None:
    await login(client, outbox, "idle@example.com")
    async with get_sessionmaker()() as db:
        await db.execute(update(UserSession).values(last_seen_at=utcnow() - timedelta(days=30)))
        await db.commit()
    assert (await client.get("/api/v1/users/me")).status_code == 401


async def test_deactivated_user_loses_access_and_cannot_login(
    client: AsyncClient, outbox: Outbox
) -> None:
    await login(client, outbox, "gone@example.com")
    async with get_sessionmaker()() as db:
        await db.execute(update(User).values(is_active=False))
        await db.commit()
    assert (await client.get("/api/v1/users/me")).status_code == 401
    await client.post(ML, json={"email": "gone@example.com"})
    r = await client.post(VERIFY, json={"token": outbox.last_token_for("gone@example.com")})
    assert r.status_code == 400


async def test_list_and_revoke_sessions(client_factory, outbox: Outbox) -> None:  # type: ignore[no-untyped-def]
    async with client_factory() as laptop, client_factory() as phone:
        laptop_headers = await login(laptop, outbox, "multi-device@example.com")
        await login(phone, outbox, "multi-device@example.com")

        sessions = (await laptop.get("/api/v1/auth/sessions")).json()
        assert len(sessions) == 2
        assert sum(s["current"] for s in sessions) == 1

        r = await laptop.post("/api/v1/auth/sessions/revoke-others", headers=laptop_headers)
        assert r.json() == {"revoked": 1}
        assert (await phone.get("/api/v1/users/me")).status_code == 401
        assert (await laptop.get("/api/v1/users/me")).status_code == 200
