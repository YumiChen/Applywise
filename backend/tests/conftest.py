"""Test fixtures.

Integration tests run against a real PostgreSQL database (schema created by Alembic, so
migrations are exercised too) and an in-memory fake Redis. External services are mocked.

Set TEST_DATABASE_URL to point at a disposable database, e.g.
  postgresql+asyncpg://applywise:devpassword@localhost:55432/applywise_test
"""

import os

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("APP_SECRET", "test-secret-0123456789-abcdefghijklmnopqrstuvwxyz")
os.environ.setdefault("COOKIE_SECURE", "false")
os.environ.setdefault("EMAIL_BACKEND", "console")
os.environ.setdefault("TRUSTED_PROXY_HOPS", "1")
os.environ.setdefault("PUBLIC_APP_URL", "http://testserver")
# Fixed throwaway test key (not a secret).
os.environ.setdefault("DATA_ENCRYPTION_KEYS", "q6Wb1Lq0Hk1oQ5bq3HTbV2z9uH7t2b8R0F3pXy9ZkKs=")
import tempfile  # noqa: E402

os.environ["STORAGE_LOCAL_PATH"] = tempfile.mkdtemp(prefix="applywise-test-uploads-")
os.environ["STORAGE_BACKEND"] = "local"
# Never read the developer's backend/.env, and ignore AI settings from the shell.
os.environ["APP_ENV_FILE"] = ""
for _var in list(os.environ):
    if _var.startswith(("LLM_", "EMBEDDING_")) or _var in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GOOGLE_API_KEY",
        "HF_TOKEN",
    ):
        os.environ.pop(_var, None)
os.environ.setdefault(
    "TEST_DATABASE_URL", "postgresql+asyncpg://applywise:devpassword@localhost:55432/applywise_test"
)
os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]

import re  # noqa: E402
from collections.abc import AsyncIterator, Iterator  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402

import asyncpg  # noqa: E402
import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fakeredis import FakeAsyncRedis  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app.database import get_sessionmaker  # noqa: E402
from app.main import create_app  # noqa: E402
from app.utils.redis import get_redis  # noqa: E402

_BACKEND_DIR = os.path.dirname(os.path.dirname(__file__))


async def _ensure_database(url: str) -> None:
    parsed = make_url(url)
    admin = await asyncpg.connect(
        user=parsed.username,
        password=parsed.password,
        host=parsed.host,
        port=parsed.port,
        database="postgres",
    )
    try:
        await admin.execute(f'DROP DATABASE IF EXISTS "{parsed.database}" WITH (FORCE)')
        await admin.execute(f'CREATE DATABASE "{parsed.database}"')
    finally:
        await admin.close()


@pytest.fixture(scope="session", autouse=True)
async def database() -> AsyncIterator[None]:
    await _ensure_database(os.environ["TEST_DATABASE_URL"])
    cfg = Config(os.path.join(_BACKEND_DIR, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(_BACKEND_DIR, "migrations"))
    import asyncio

    # Alembic's env.py calls asyncio.run(); run it off the test loop.
    await asyncio.to_thread(command.upgrade, cfg, "head")
    yield


@pytest.fixture(autouse=True)
async def clean_tables() -> AsyncIterator[None]:
    yield
    async with get_sessionmaker()() as session:
        await session.execute(
            text(
                "TRUNCATE users, magic_link_tokens, user_sessions, audit_events, resumes, "
                "user_profiles, application_answers, llm_runs, jobs, job_matches, job_reviews, "
                "job_preferences, job_embeddings, ingestion_runs, applications, job_events, "
                "browser_sessions, job_links CASCADE"
            )
        )
        await session.commit()


@dataclass
class Outbox:
    links: list[tuple[str, str]] = field(default_factory=list)

    def last_token_for(self, email: str) -> str:
        for to, link in reversed(self.links):
            if to == email:
                match = re.search(r"#token=([\w-]+)$", link)
                assert match, link
                return match.group(1)
        raise AssertionError(f"no magic link sent to {email}")


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> Outbox:
    from app.workers import tasks

    box = Outbox()
    monkeypatch.setattr(
        tasks.send_magic_link_email,
        "delay",
        lambda email, link, ttl: box.links.append((email, link)),
    )
    return box


@dataclass
class ExtractionQueue:
    ids: list[str] = field(default_factory=list)


@pytest.fixture
def extraction_queue(monkeypatch: pytest.MonkeyPatch) -> ExtractionQueue:
    from app.workers import tasks

    q = ExtractionQueue()
    monkeypatch.setattr(tasks.extract_resume, "delay", lambda rid: q.ids.append(rid))
    return q


@dataclass
class DiscoveryQueue:
    calls: list[tuple[str, bool, bool]] = field(default_factory=list)  # (user_id, backfill, full)


@pytest.fixture(autouse=True)
def discovery_queue(monkeypatch: pytest.MonkeyPatch) -> DiscoveryQueue:
    """Capture discovery dispatches instead of sending them to Celery."""
    from app.workers import dispatch

    q = DiscoveryQueue()
    monkeypatch.setattr(
        dispatch,
        "start_discovery",
        lambda uid, *, backfill, full: q.calls.append((str(uid), backfill, full)),
    )
    return q


@dataclass
class TailoringQueue:
    ids: list[str] = field(default_factory=list)


@pytest.fixture(autouse=True)
def tailoring_queue(monkeypatch: pytest.MonkeyPatch) -> TailoringQueue:
    """Capture tailoring dispatches instead of sending them to Celery."""
    from app.workers import dispatch

    q = TailoringQueue()
    monkeypatch.setattr(dispatch, "start_tailoring", lambda app_id: q.ids.append(str(app_id)))
    return q


@dataclass
class LinkQueue:
    ids: list[str] = field(default_factory=list)


@pytest.fixture(autouse=True)
def link_queue(monkeypatch: pytest.MonkeyPatch) -> LinkQueue:
    """Capture job-link reads instead of sending them to Celery."""
    from app.workers import dispatch

    q = LinkQueue()
    monkeypatch.setattr(dispatch, "read_job_link", lambda lid: q.ids.append(str(lid)))
    return q


@dataclass
class BrowserQueue:
    advance: list[str] = field(default_factory=list)
    stop: list[str] = field(default_factory=list)
    cover_letters: list[str] = field(default_factory=list)


@pytest.fixture(autouse=True)
def browser_queue(monkeypatch: pytest.MonkeyPatch) -> BrowserQueue:
    """Capture browser-session dispatches instead of sending them to Celery."""
    from app.workers import dispatch

    q = BrowserQueue()
    monkeypatch.setattr(dispatch, "advance_browser", lambda sid: q.advance.append(str(sid)))
    monkeypatch.setattr(dispatch, "stop_browser", lambda sid: q.stop.append(str(sid)))
    monkeypatch.setattr(
        dispatch, "start_cover_letter", lambda app_id: q.cover_letters.append(str(app_id))
    )
    return q


class FakeBrowserProvider:
    """Stands in for Browser Use Cloud. Runs stay "running" until a test finishes them."""

    name = "fake"
    LIVE_URL = "https://live.browser.example/view/secret-token-123"

    def __init__(self) -> None:
        from app.services.browser.provider import BrowserProviderError

        self.runs: dict[str, dict] = {}
        self.created: list[dict] = []
        self.cancelled: list[str] = []
        self.ended: list[tuple[str, str | None]] = []
        self.create_error: BrowserProviderError | None = None
        self.upload_error: BrowserProviderError | None = None
        self.workspaces: list[str] = []
        self.uploads: list[tuple[str, str, bytes]] = []  # (workspace, name, content)
        self.deleted_workspaces: list[tuple[str, list[str]]] = []
        self.browser_running: bool | None = True  # what browser_alive answers

    async def create_workspace(self):  # type: ignore[no-untyped-def]
        self.workspaces.append(f"ws-{len(self.workspaces) + 1}")
        return self.workspaces[-1]

    async def upload_files(self, workspace_id, files):  # type: ignore[no-untyped-def]
        from app.services.browser.provider import UploadedFile

        if self.upload_error:
            raise self.upload_error
        out = []
        for f in files:
            self.uploads.append((workspace_id, f.name, f.content))
            out.append(
                UploadedFile(id=f"file-{len(self.uploads)}", name=f.name, path=f"uploads/{f.name}")
            )
        return out

    async def delete_workspace(self, workspace_id, paths):  # type: ignore[no-untyped-def]
        self.deleted_workspaces.append((workspace_id, list(paths)))

    async def create_run(  # type: ignore[no-untyped-def]
        self,
        *,
        task,
        session_id,
        output_schema,
        keep_alive_s,
        max_cost_usd,
        workspace_id=None,
        attached_file_ids=None,
    ):
        from app.services.browser.provider import ProviderEvent, RunStarted

        if self.create_error:
            raise self.create_error
        n = len(self.created) + 1
        run_id, sid = f"run-{n}", session_id or f"sess-{n}"
        self.created.append(
            {
                "task": task,
                "session_id": session_id,
                "schema": output_schema,
                "workspace_id": workspace_id,
                "files": list(attached_file_ids or []),
            }
        )
        event = "browser.reattached" if session_id else "browser.ready"
        self.runs[run_id] = {
            "status": "running",
            "output": None,
            "events": [
                ProviderEvent("agent.step", {"text": "looking"}),
                ProviderEvent(
                    event, {"live_view_url": self.LIVE_URL, "browser_session_id": "br-1"}
                ),
            ],
        }
        return RunStarted(run_id=run_id, session_id=sid)

    async def run_status(self, run_id):  # type: ignore[no-untyped-def]
        return self.runs[run_id]["status"]

    async def get_run(self, run_id):  # type: ignore[no-untyped-def]
        from app.services.browser.provider import RunResult

        r = self.runs[run_id]
        return RunResult(status=r["status"], output=r["output"], error=None, cost_usd=0.25)

    async def run_events(self, run_id, after):  # type: ignore[no-untyped-def]
        from app.services.browser.provider import EventPage

        events = self.runs[run_id]["events"][after:]
        return EventPage(events=events, next_after=after + len(events), has_more=False)

    async def session_cost(self, session_id):  # type: ignore[no-untyped-def]
        from app.services.browser.provider import SessionCost

        return SessionCost(browser_usd=0.05, proxy_usd=0.02)

    async def browser_alive(self, browser_id):  # type: ignore[no-untyped-def]
        return self.browser_running

    async def cancel_run(self, run_id):  # type: ignore[no-untyped-def]
        self.cancelled.append(run_id)
        if self.runs[run_id]["status"] == "running":
            self.runs[run_id]["status"] = "cancelled"

    async def end_session(self, session_id, browser_id):  # type: ignore[no-untyped-def]
        self.ended.append((session_id, browser_id))

    def finish(self, run_id: str, output: dict | None, status: str = "completed") -> None:
        self.runs[run_id].update(status=status, output=output)


_BROWSER: dict[str, FakeBrowserProvider | None] = {"provider": None}


@pytest.fixture
def fake_browser() -> Iterator[FakeBrowserProvider]:
    """Enable browser automation with a fake provider (API and worker functions)."""
    provider = FakeBrowserProvider()
    _BROWSER["provider"] = provider
    yield provider
    _BROWSER["provider"] = None


def _override_browser(app) -> None:  # type: ignore[no-untyped-def]
    from app.services.browser.provider import get_browser_provider

    app.dependency_overrides[get_browser_provider] = lambda: _BROWSER["provider"]


class FakeChatModel:
    """Stands in for a LangChain chat model; returns a canned structured result."""

    def __init__(self, result: object = None, error: Exception | None = None) -> None:
        self.result = result
        self.error = error
        self.calls: list[list] = []

    def with_structured_output(self, schema, include_raw: bool = False):  # type: ignore[no-untyped-def]
        from langchain_core.messages import AIMessage
        from langchain_core.runnables import RunnableLambda

        async def _run(messages):  # type: ignore[no-untyped-def]
            self.calls.append(messages)
            if self.error:
                raise self.error
            parsed = (
                self.result
                if isinstance(self.result, schema)
                else schema.model_validate(self.result)
            )
            raw = AIMessage(
                content="",
                usage_metadata={"input_tokens": 120, "output_tokens": 80, "total_tokens": 200},
            )
            return {"raw": raw, "parsed": parsed, "parsing_error": None}

        return RunnableLambda(_run)


@pytest.fixture
def fake_llm(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """Enable AI with a fake provider. Returns a setter for the model's behaviour."""
    from app.config import get_settings
    from app.services import llm_service

    settings = get_settings()
    monkeypatch.setattr(settings, "llm_model", "openai:test-model")
    from pydantic import SecretStr

    monkeypatch.setattr(settings, "openai_api_key", SecretStr("sk-test"))
    holder: dict[str, FakeChatModel] = {"model": FakeChatModel(result={})}
    monkeypatch.setattr(llm_service, "chat_model_factory", lambda _s, _spec: holder["model"])

    def set_model(result: object = None, error: Exception | None = None) -> FakeChatModel:
        holder["model"] = FakeChatModel(result=result, error=error)
        return holder["model"]

    return set_model


@pytest.fixture
async def redis() -> AsyncIterator[FakeAsyncRedis]:
    client = FakeAsyncRedis(decode_responses=True)
    yield client
    await client.flushall()
    await client.aclose()


@pytest.fixture
async def client(
    redis: FakeAsyncRedis, outbox: Outbox, extraction_queue: ExtractionQueue
) -> AsyncIterator[AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_redis] = lambda: redis
    _override_browser(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c


def make_client_factory(redis: FakeAsyncRedis):  # type: ignore[no-untyped-def]
    app = create_app()
    app.dependency_overrides[get_redis] = lambda: redis
    _override_browser(app)

    def factory() -> AsyncClient:
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")

    return factory


@pytest.fixture
def client_factory(redis: FakeAsyncRedis, outbox: Outbox, extraction_queue: ExtractionQueue):  # type: ignore[no-untyped-def]
    return make_client_factory(redis)


async def login(client: AsyncClient, outbox: Outbox, email: str) -> dict[str, str]:
    """Run the full magic-link flow; returns headers needed for unsafe requests."""
    r = await client.post("/api/v1/auth/magic-link", json={"email": email})
    assert r.status_code == 202, r.text
    token = outbox.last_token_for(email.lower())
    r = await client.post("/api/v1/auth/verify", json={"token": token})
    assert r.status_code == 200, r.text
    return {"X-CSRF-Token": client.cookies["aw_csrf"]}
