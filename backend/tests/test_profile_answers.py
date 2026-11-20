from httpx import AsyncClient
from sqlalchemy import select

from app.database import get_sessionmaker
from app.models import ApplicationAnswer
from tests.conftest import Outbox, login

P = "/api/v1/profile"
A = "/api/v1/application-answers"


async def test_profile_roundtrip(client: AsyncClient, outbox: Outbox) -> None:
    h = await login(client, outbox, "prof@example.com")
    assert (await client.get(P)).json()["legal_name"] is None
    body = {
        "legal_name": "Jane Q. Doe",
        "preferred_name": "Jane",
        "pronouns": "she/her",
        "contact_information": {
            "phone": "+1 555 0100",
            "city": "Toronto",
            "country": "Canada",
            "links": ["https://linkedin.com/in/jane"],
        },
    }
    r = await client.put(P, json=body, headers=h)
    assert r.status_code == 200
    got = (await client.get(P)).json()
    assert got["preferred_name"] == "Jane"
    assert got["contact_information"]["links"] == ["https://linkedin.com/in/jane"]

    bad = {**body, "contact_information": {"links": ["javascript:alert(1)"]}}
    assert (await client.put(P, json=bad, headers=h)).status_code == 422


async def test_catalog_lists_all_questions_unanswered(client: AsyncClient, outbox: Outbox) -> None:
    await login(client, outbox, "cat@example.com")
    answers = (await client.get(A)).json()
    keys = {a["question_key"] for a in answers}
    assert {
        "work_authorization",
        "requires_sponsorship",
        "disability_status",
        "veteran_status",
    } <= keys
    assert all(a["answer_state"] == "unanswered" for a in answers)
    protected = [a for a in answers if a["sensitivity"] == "protected"]
    assert protected and all(a["share_policy"] == "ask_each_time" for a in protected)
    assert all(a["share_policy"] is None for a in answers if a["sensitivity"] != "protected")


async def test_save_answers_encrypted_at_rest(client: AsyncClient, outbox: Outbox) -> None:
    h = await login(client, outbox, "ans@example.com")
    r = await client.put(
        A,
        json={
            "answers": [
                {"question_key": "work_authorization", "answer": "Canada (citizen)"},
                {"question_key": "requires_sponsorship", "answer": "No"},
                {"question_key": "disability_status", "prefer_not_to_answer": True},
                {
                    "question_key": "veteran_status",
                    "answer": "I am not a veteran",
                    "share_policy": "never",
                },
                {"question_key": "earliest_start_date", "answer": "2027-01-15"},
            ]
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    by_key = {a["question_key"]: a for a in r.json()}
    assert by_key["work_authorization"]["answer"] == "Canada (citizen)"
    assert by_key["disability_status"]["answer_state"] == "prefer_not_to_answer"
    assert by_key["disability_status"]["answer"] is None
    assert by_key["veteran_status"]["share_policy"] == "never"

    async with get_sessionmaker()() as db:
        rows = (await db.execute(select(ApplicationAnswer))).scalars().all()
    assert len(rows) == 5
    for row in rows:
        assert row.answer_encrypted is None or "Canada" not in row.answer_encrypted
    assert next(
        r for r in rows if r.question_key == "work_authorization"
    ).answer_encrypted.startswith("gAAAA")


async def test_answer_validation(client: AsyncClient, outbox: Outbox) -> None:
    h = await login(client, outbox, "val@example.com")
    for item in (
        {"question_key": "requires_sponsorship", "answer": "Maybe"},
        {"question_key": "earliest_start_date", "answer": "next week"},
        {"question_key": "linkedin_url", "answer": "linkedin.com/in/x"},
        {"question_key": "not_a_question", "answer": "x"},
        {"question_key": "custom:why-us"},  # custom answers need a question
    ):
        r = await client.put(
            A, json={"answers": [{**item, "answer": item.get("answer", "x")}]}, headers=h
        )
        assert r.status_code == 422, item


async def test_custom_answers_and_clearing(client: AsyncClient, outbox: Outbox) -> None:
    h = await login(client, outbox, "custom@example.com")
    await client.put(
        A,
        json={
            "answers": [
                {
                    "question_key": "custom:why-remote",
                    "question": "Why remote work?",
                    "answer": "I do my best focused work remotely.",
                },
                {"question_key": "notice_period", "answer": "2 weeks"},
            ]
        },
        headers=h,
    )
    answers = (await client.get(A)).json()
    custom = [a for a in answers if a["is_custom"]]
    assert custom[0]["question"] == "Why remote work?" and custom[0]["group"] == "Custom answers"

    await client.put(
        A, json={"answers": [{"question_key": "notice_period", "answer": ""}]}, headers=h
    )
    notice = next(a for a in (await client.get(A)).json() if a["question_key"] == "notice_period")
    assert notice["answer_state"] == "unanswered"

    assert (await client.delete(f"{A}/custom:why-remote", headers=h)).status_code == 204
    assert not [a for a in (await client.get(A)).json() if a["is_custom"]]


async def test_answers_and_profile_isolated(client_factory, outbox: Outbox) -> None:  # type: ignore[no-untyped-def]
    async with client_factory() as alice, client_factory() as bob:
        ha = await login(alice, outbox, "alice-a@example.com")
        await login(bob, outbox, "bob-a@example.com")
        await alice.put(
            A,
            json={"answers": [{"question_key": "notice_period", "answer": "1 month"}]},
            headers=ha,
        )
        await alice.put(P, json={"legal_name": "Alice"}, headers=ha)
        bob_notice = next(
            a for a in (await bob.get(A)).json() if a["question_key"] == "notice_period"
        )
        assert bob_notice["answer"] is None
        assert (await bob.get(P)).json()["legal_name"] is None


async def test_undecryptable_answer_does_not_break_the_list(
    client: AsyncClient, outbox: Outbox
) -> None:
    from cryptography.fernet import Fernet

    h = await login(client, outbox, "oldkey@example.com")
    r = await client.put(
        A,
        json={
            "answers": [
                {"question_key": "work_authorization", "answer": "Canada (citizen)"},
                {"question_key": "requires_sponsorship", "answer": "No"},
            ]
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    # Simulate a value written under an encryption key that's no longer configured.
    async with get_sessionmaker()() as db:
        row = (
            await db.execute(
                select(ApplicationAnswer).where(
                    ApplicationAnswer.question_key == "work_authorization"
                )
            )
        ).scalar_one()
        row.answer_encrypted = Fernet(Fernet.generate_key()).encrypt(b"x").decode()
        await db.commit()

    r = await client.get(A)
    assert r.status_code == 200, r.text
    by_key = {a["question_key"]: a for a in r.json()}
    assert by_key["work_authorization"]["unreadable"] is True
    assert by_key["work_authorization"]["answer"] is None
    assert by_key["work_authorization"]["answer_state"] == "unanswered"
    assert by_key["requires_sponsorship"]["answer"] == "No"
    assert by_key["requires_sponsorship"]["unreadable"] is False

    # Re-entering it fixes it.
    r = await client.put(
        A,
        json={"answers": [{"question_key": "work_authorization", "answer": "Canada (PR)"}]},
        headers=h,
    )
    assert r.status_code == 200, r.text
    fixed = {a["question_key"]: a for a in r.json()}["work_authorization"]
    assert fixed["answer"] == "Canada (PR)" and fixed["unreadable"] is False
