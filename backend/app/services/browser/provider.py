"""Browser provider boundary.

The application workflow talks to a cloud browser through this protocol only, so the hosted
provider (Browser Use Cloud) can be swapped for a self-hosted one later.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol

# Normalized run states.
RUN_PENDING = "pending"
RUN_RUNNING = "running"
RUN_COMPLETED = "completed"
RUN_FAILED = "failed"
RUN_CANCELLED = "cancelled"
TERMINAL_RUN_STATES = frozenset({RUN_COMPLETED, RUN_FAILED, RUN_CANCELLED})


class BrowserProviderError(Exception):
    """A provider call failed. The message is safe to show to the user."""

    def __init__(self, message: str, *, retryable: bool = False, status: int | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.status = status


@dataclass(frozen=True)
class RunStarted:
    run_id: str
    session_id: str


@dataclass(frozen=True)
class RunResult:
    status: str
    output: dict[str, Any] | None = None
    error: str | None = None
    cost_usd: float = 0.0


@dataclass(frozen=True)
class SessionCost:
    """What a session's browser has cost so far (agent/model cost is per run, in RunResult)."""

    browser_usd: float
    proxy_usd: float


@dataclass(frozen=True)
class FileToUpload:
    name: str
    content: bytes
    content_type: str = "application/pdf"


@dataclass(frozen=True)
class UploadedFile:
    id: str
    name: str
    path: str  # where the agent finds it, e.g. "uploads/Jane Doe Resume.pdf"


@dataclass(frozen=True)
class ProviderEvent:
    type: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EventPage:
    events: list[ProviderEvent]
    next_after: int
    has_more: bool


class BrowserProvider(Protocol):
    name: str

    async def create_run(
        self,
        *,
        task: str,
        session_id: str | None,
        output_schema: dict[str, Any],
        keep_alive_s: int,
        max_cost_usd: float,
        workspace_id: str | None = None,
        attached_file_ids: list[str] | None = None,
    ) -> RunStarted:
        """Start an agent run; ``session_id`` continues an existing browser and conversation.
        ``attached_file_ids`` are files (from ``upload_files``) the agent can use in this run."""
        ...

    async def create_workspace(self) -> str:
        """A file store for one session's documents. Returns its id."""
        ...

    async def upload_files(
        self, workspace_id: str, files: list[FileToUpload]
    ) -> list[UploadedFile]: ...

    async def delete_workspace(self, workspace_id: str, paths: list[str]) -> None:
        """Delete the uploaded files, then the workspace. Idempotent."""
        ...

    async def run_status(self, run_id: str) -> str: ...

    async def get_run(self, run_id: str) -> RunResult: ...

    async def run_events(self, run_id: str, after: int) -> EventPage: ...

    async def session_cost(self, session_id: str) -> SessionCost | None:
        """Browser time and proxy cost of the session's browser, or None if unavailable."""
        ...

    async def browser_alive(self, browser_id: str) -> bool | None:
        """Whether the provider's browser is still running (None: couldn't tell)."""
        ...

    async def cancel_run(self, run_id: str) -> None:
        """Stop the agent. Idempotent; the browser stays open for its keep-alive period."""
        ...

    async def end_session(self, session_id: str, browser_id: str | None) -> None:
        """Close the browser and end the conversation. Idempotent."""
        ...


def get_browser_provider() -> BrowserProvider | None:
    """The configured provider, or None when browser automation is disabled."""
    from app.config import get_settings
    from app.services.browser.browser_use_cloud import BrowserUseCloudProvider

    settings = get_settings()
    if not settings.browser_automation_enabled:
        return None
    return BrowserUseCloudProvider(settings)
