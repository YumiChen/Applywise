"""Browser Use Cloud (API v4) over plain HTTP.

Verified against https://docs.browser-use.com (2026-11-19):

* auth header ``X-Browser-Use-API-Key``; base ``https://api.browser-use.com/api/v4``;
* ``POST /runs`` {task, model?, sessionId?, keepAlive, outputSchema, maxCostUsd}
  -> {id, status, sessionId, ...};
* ``GET /runs/{id}/status`` -> {status: queued|dispatching|running|completed|failed|cancelled};
* ``GET /runs/{id}`` -> {status, output, result, error, totalCostUsd, ...};
* ``GET /runs/{id}/events?after=`` -> {events: [{type, data}], hasMore, nextAfter};
  ``browser.ready`` / ``browser.reattached`` carry ``data.live_view_url`` and
  ``data.browser_session_id``;
* ``GET /sessions/{id}/cost`` -> {browserCostUsd, proxyCostUsd} — a run's ``totalCostUsd`` is
  its model cost only; browser time (incl. keep-alive idle) and proxy are billed per session;
* ``browserSettings.proxyCountryCode`` on the first run picks the proxy country (null = none);
* files: ``POST /workspaces`` -> {id}; ``POST /workspaces/{id}/files/upload``
  {files: [{name, size, contentType}]} -> {files: [{id, name, path, uploadUrl}]}, then a plain
  PUT of the bytes to ``uploadUrl`` (presigned, 5 min); runs see them via ``workspaceId`` +
  ``attachedFileIds``; ``DELETE /workspaces/{id}/files?path=`` deletes a file and
  ``DELETE /workspaces/{id}`` archives the workspace (archiving alone keeps the files);
* ``POST /runs/{id}/cancel``; ``DELETE /sessions/{id}`` (cancels any run, idempotent);
  ``PATCH /browsers/{id}`` {"action": "stop"}.

V4 has no pause/resume: "take control" cancels the run (the browser stays open for its
keep-alive period) and "hand back" starts a follow-up run in the same session.

Responses are never logged: the Live View URL in run events is a credential.
"""

from typing import Any

import httpx

from app.config import Settings
from app.logging import get_logger
from app.services.browser.provider import (
    RUN_CANCELLED,
    RUN_COMPLETED,
    RUN_FAILED,
    RUN_PENDING,
    RUN_RUNNING,
    BrowserProviderError,
    EventPage,
    FileToUpload,
    ProviderEvent,
    RunResult,
    RunStarted,
    SessionCost,
    UploadedFile,
)

log = get_logger(__name__)

_STATUS = {
    "queued": RUN_PENDING,
    "dispatching": RUN_PENDING,
    "running": RUN_RUNNING,
    "completed": RUN_COMPLETED,
    "failed": RUN_FAILED,
    "cancelled": RUN_CANCELLED,
}


def _message(response: httpx.Response) -> str:
    status = response.status_code
    if status == 401:
        return "Browser Use rejected the API key. Check BROWSER_USE_API_KEY."
    if status == 402:
        return "The Browser Use account is out of credits or over its spending limit."
    if status == 403:
        return "Browser Use refused the request (the model may not be available on this plan)."
    if status == 409:
        return "The browser is still busy with a previous step. Try again in a moment."
    if status == 429:
        return "Browser Use is busy (rate or concurrency limit). Try again shortly."
    if status == 422:
        return "Browser Use rejected the request. Check BROWSER_USE_MODEL."
    if status >= 500:
        return "Browser Use is temporarily unavailable. Try again shortly."
    return f"Browser Use request failed ({status})."


class BrowserUseCloudProvider:
    name = "browser_use_cloud"

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        assert settings.browser_use_api_key is not None
        self._key = settings.browser_use_api_key.get_secret_value().strip()
        self._base = settings.browser_use_base_url.rstrip("/")
        self._model = settings.browser_use_model
        self._timeout = settings.browser_use_timeout_s
        proxy = (settings.browser_use_proxy_country or "").strip().lower()
        # None = provider default; "" (from "none") = no proxy.
        self._proxy: str | None = None if not proxy else ("" if proxy == "none" else proxy)
        self._transport = transport

    async def _request(
        self, method: str, path: str, *, json: Any = None, params: Any = None, ok404: bool = False
    ) -> Any:
        try:
            async with httpx.AsyncClient(
                base_url=self._base,
                timeout=self._timeout,
                transport=self._transport,
                headers={"X-Browser-Use-API-Key": self._key},
            ) as client:
                response = await client.request(method, path, json=json, params=params)
        except httpx.HTTPError as exc:
            raise BrowserProviderError(
                "Couldn't reach Browser Use. Try again shortly.", retryable=True
            ) from exc
        if ok404 and response.status_code == 404:
            return None
        if response.status_code >= 400:
            # Status only: error bodies may echo request data.
            log.warning("browser_use_error", method=method, status=response.status_code)
            raise BrowserProviderError(
                _message(response),
                retryable=response.status_code in (409, 429, 503) or response.status_code >= 500,
                status=response.status_code,
            )
        if response.status_code == 204 or not response.content:
            return None
        return response.json()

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
        body: dict[str, Any] = {
            "task": task,
            "keepAlive": keep_alive_s,
            "outputSchema": output_schema,
            "maxCostUsd": max_cost_usd,
        }
        if self._model:
            body["model"] = self._model
        if workspace_id:
            body["workspaceId"] = workspace_id
        if attached_file_ids:
            body["attachedFileIds"] = attached_file_ids[:20]
        if session_id:
            body["sessionId"] = session_id
        elif self._proxy is not None:
            # Browser settings apply when the session's browser is created (the first run).
            body["browserSettings"] = {"proxyCountryCode": self._proxy or None}
        data = await self._request("POST", "/runs", json=body)
        return RunStarted(run_id=str(data["id"]), session_id=str(data["sessionId"]))

    async def run_status(self, run_id: str) -> str:
        data = await self._request("GET", f"/runs/{run_id}/status")
        return _STATUS.get(str(data.get("status")), RUN_RUNNING)

    async def get_run(self, run_id: str) -> RunResult:
        data = await self._request("GET", f"/runs/{run_id}")
        try:
            cost = float(data.get("totalCostUsd") or 0)
        except (TypeError, ValueError):
            cost = 0.0
        output = data.get("output")
        return RunResult(
            status=_STATUS.get(str(data.get("status")), RUN_RUNNING),
            output=output if isinstance(output, dict) else None,
            error=(str(data["error"])[:300] if data.get("error") else None),
            cost_usd=cost,
        )

    async def run_events(self, run_id: str, after: int) -> EventPage:
        data = await self._request(
            "GET",
            f"/runs/{run_id}/events",
            params={"after": after, "limit": 200, "include_output": "false"},
        )
        events = [
            ProviderEvent(type=str(e.get("type", "")), data=e.get("data") or {})
            for e in data.get("events") or []
            if isinstance(e, dict)
        ]
        next_after = data.get("nextAfter")
        return EventPage(
            events=events,
            next_after=int(next_after) if isinstance(next_after, int) else after,
            has_more=bool(data.get("hasMore")),
        )

    async def session_cost(self, session_id: str) -> SessionCost | None:
        data = await self._request("GET", f"/sessions/{session_id}/cost", ok404=True)
        if not isinstance(data, dict):
            return None

        def usd(key: str) -> float:
            try:
                return max(float(data.get(key) or 0), 0.0)
            except (TypeError, ValueError):
                return 0.0

        return SessionCost(browser_usd=usd("browserCostUsd"), proxy_usd=usd("proxyCostUsd"))

    async def browser_alive(self, browser_id: str) -> bool | None:
        """``GET /browsers/{id}`` -> {status: active|stopped, ...} (verified 2026-11-20). Browser
        Use stops an agent's browser ~2 min after its last run unless keepAlive is honored (it
        is ignored on the free tier), and stops every browser when the account runs out of
        credits."""
        try:
            data = await self._request("GET", f"/browsers/{browser_id}", ok404=True)
        except BrowserProviderError:
            return None
        if data is None:
            return False
        if not isinstance(data, dict) or not isinstance(data.get("status"), str):
            return None
        return data["status"] not in ("stopped", "failed", "timed_out", "expired")

    async def create_workspace(self) -> str:
        data = await self._request("POST", "/workspaces", json={"name": "applywise"})
        return str(data["id"])

    async def upload_files(
        self, workspace_id: str, files: list[FileToUpload]
    ) -> list[UploadedFile]:
        if not files:
            return []
        data = await self._request(
            "POST",
            f"/workspaces/{workspace_id}/files/upload",
            json={
                "files": [
                    {"name": f.name, "size": len(f.content), "contentType": f.content_type}
                    for f in files
                ],
                "allowOverrides": True,
            },
        )
        slots = data.get("files") or []
        if len(slots) != len(files):
            raise BrowserProviderError("Browser Use couldn't take the files.", retryable=True)
        out: list[UploadedFile] = []
        for f, slot in zip(files, slots, strict=True):
            try:
                # Presigned storage URL: no API key, exact type and length.
                async with httpx.AsyncClient(
                    timeout=self._timeout, transport=self._transport
                ) as client:
                    response = await client.put(
                        str(slot["uploadUrl"]),
                        content=f.content,
                        headers={"Content-Type": f.content_type},
                    )
            except httpx.HTTPError as exc:
                raise BrowserProviderError(
                    "Couldn't upload a file to Browser Use.", retryable=True
                ) from exc
            if response.status_code >= 400:
                log.warning("browser_use_upload_error", status=response.status_code)
                raise BrowserProviderError(
                    "Couldn't upload a file to Browser Use.",
                    retryable=response.status_code >= 500,
                    status=response.status_code,
                )
            out.append(
                UploadedFile(
                    id=str(slot["id"]),
                    name=str(slot.get("name") or f.name),
                    path=str(slot.get("path") or f"uploads/{f.name}"),
                )
            )
        return out

    async def delete_workspace(self, workspace_id: str, paths: list[str]) -> None:
        calls: list[tuple[str, Any]] = [
            (f"/workspaces/{workspace_id}/files", {"path": p}) for p in paths
        ]
        calls.append((f"/workspaces/{workspace_id}", None))
        for path, params in calls:
            try:
                await self._request("DELETE", path, params=params, ok404=True)
            except BrowserProviderError as exc:
                if exc.retryable:
                    raise

    async def cancel_run(self, run_id: str) -> None:
        await self._request("POST", f"/runs/{run_id}/cancel", ok404=True)

    async def end_session(self, session_id: str, browser_id: str | None) -> None:
        calls: list[tuple[str, str, Any]] = [("DELETE", f"/sessions/{session_id}", None)]
        if browser_id:
            calls.append(("PATCH", f"/browsers/{browser_id}", {"action": "stop"}))
        for method, path, body in calls:
            try:
                await self._request(method, path, json=body, ok404=True)
            except BrowserProviderError as exc:
                # Already stopped/gone counts as stopped; transient errors are retried later.
                if exc.retryable:
                    raise
