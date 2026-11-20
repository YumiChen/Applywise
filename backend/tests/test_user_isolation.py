from httpx import AsyncClient

from tests.conftest import Outbox, login


async def test_user_cannot_revoke_another_users_session(client_factory, outbox: Outbox) -> None:  # type: ignore[no-untyped-def]
    async with client_factory() as alice, client_factory() as bob:
        await login(alice, outbox, "alice@example.com")
        bob_headers = await login(bob, outbox, "bob@example.com")

        alice_session_id = (await alice.get("/api/v1/auth/sessions")).json()[0]["id"]

        r = await bob.delete(f"/api/v1/auth/sessions/{alice_session_id}", headers=bob_headers)
        assert r.status_code == 404
        assert (await alice.get("/api/v1/users/me")).status_code == 200


async def test_sessions_list_scoped_to_user(client_factory, outbox: Outbox) -> None:  # type: ignore[no-untyped-def]
    async with client_factory() as alice, client_factory() as bob:
        await login(alice, outbox, "alice2@example.com")
        await login(bob, outbox, "bob2@example.com")
        alice_ids = {s["id"] for s in (await alice.get("/api/v1/auth/sessions")).json()}
        bob_ids = {s["id"] for s in (await bob.get("/api/v1/auth/sessions")).json()}
        assert alice_ids.isdisjoint(bob_ids)
        assert len(alice_ids) == len(bob_ids) == 1


async def test_me_returns_only_own_identity(client_factory, outbox: Outbox) -> None:  # type: ignore[no-untyped-def]
    async with client_factory() as alice, client_factory() as bob:
        await login(alice, outbox, "alice3@example.com")
        await login(bob, outbox, "bob3@example.com")
        assert (await alice.get("/api/v1/users/me")).json()["email"] == "alice3@example.com"
        assert (await bob.get("/api/v1/users/me")).json()["email"] == "bob3@example.com"


async def test_health_endpoints(client: AsyncClient) -> None:
    assert (await client.get("/healthz")).json() == {"status": "ok"}
    r = await client.get("/readyz")
    assert r.status_code == 200 and r.json() == {"database": "ok", "redis": "ok"}
