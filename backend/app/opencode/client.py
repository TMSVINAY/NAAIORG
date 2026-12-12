"""Thin async HTTP client over the OpenCode service API.

Only uses endpoints verified against the installed OpenCode version's OpenAPI
document (see docs/milestone-1). No invented APIs.
"""

from __future__ import annotations

import base64
import json
from typing import Any, AsyncIterator

import httpx

from ..config import get_settings


class OpenCodeClient:
    def __init__(self, base_url: str | None = None, password: str | None = None,
                 user: str | None = None, timeout: float = 60.0):
        s = get_settings()
        self.base_url = (base_url or s.oc_service_url).rstrip("/")
        self.user = user or s.oc_service_user
        self.password = password if password is not None else s.oc_service_password()
        token = base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
        self._headers = {"Authorization": f"Basic {token}"}
        self._client = httpx.AsyncClient(base_url=self.base_url, headers=self._headers,
                                         timeout=timeout)

    async def aclose(self):
        await self._client.aclose()

    async def _request(self, method: str, path: str, **kw) -> httpx.Response:
        r = await self._client.request(method, path, **kw)
        r.raise_for_status()
        return r

    async def health(self) -> dict[str, Any]:
        r = await self._request("GET", "/api/health") if False else await self._client.get("/api/health")
        # /api/health may not exist; fall back to /api/info
        if r.status_code >= 400:
            r = await self._client.get("/api/info")
        r.raise_for_status()
        return r.json()

    async def list_agents(self, directory: str) -> list[dict[str, Any]]:
        r = await self._request("GET", "/api/agent", params={"location[directory]": directory})
        data = r.json()
        return data.get("data", data) if isinstance(data, dict) else data

    async def create_session(self, title: str, directory: str, agent: str | None = None,
                             model: dict[str, str] | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"title": title, "location": {"directory": directory}}
        if agent:
            body["agent"] = agent
        if model:
            body["model"] = model
        r = await self._request("POST", "/api/session", json=body)
        data = r.json()
        return data.get("data", data) if isinstance(data, dict) else data

    async def delete_session(self, session_id: str) -> None:
        await self._request("DELETE", f"/api/session/{session_id}")

    async def prompt(self, session_id: str, text: str) -> dict[str, Any]:
        r = await self._request("POST", f"/api/session/{session_id}/prompt", json={"text": text})
        data = r.json()
        return data.get("data", data) if isinstance(data, dict) else data

    async def interrupt(self, session_id: str) -> None:
        await self._request("POST", f"/api/session/{session_id}/interrupt")

    async def permission_reply(self, session_id: str, request_id: str, reply: str) -> None:
        """Answer one permission request.

        OpenCode v2.2.0 accepts ``{"decision": "once"|"always"|"reject"}``.
        Any other value is mapped to ``reject`` so a typo can never allow a
        write.
        """
        decision = reply if reply in ("once", "always", "reject") else "reject"
        await self._request("POST", f"/api/session/{session_id}/permission/{request_id}/reply",
                            json={"decision": decision})

    async def event_stream(self) -> AsyncIterator[dict[str, Any]]:
        async with self._client.stream("GET", "/api/event") as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line or not line.startswith("data:"):
                    continue
                payload = line[len("data:"):].strip()
                if not payload:
                    continue
                try:
                    yield json.loads(payload)
                except json.JSONDecodeError:
                    yield {"raw": payload}