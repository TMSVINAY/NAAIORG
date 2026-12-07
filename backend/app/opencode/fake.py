"""In-memory fake of OpenCodeClient for tests and offline development."""

from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator

DEFAULT_REPORT = """=== TASK REPORT ===
TASK: fake
STATUS: DONE
FILES CHANGED:
 - (none)
SUMMARY: fake completed the task
VERIFICATION:
 - command: true
   result: ok
KNOWN LIMITATIONS:
 - fake test double; nothing was really done
OPEN QUESTIONS:
 - (none)
=== END REPORT ==="""


class _Resp:
    def __init__(self, data: Any):
        self._data = data

    def json(self) -> Any:
        return self._data


class FakeOpenCode:
    def __init__(self):
        self.sessions: dict[str, dict[str, Any]] = {}
        self.agents: list[dict[str, Any]] = []
        self.prompts: list[tuple[str, str]] = []
        self.messages: dict[str, list[dict[str, Any]]] = {}
        self._events: asyncio.Queue = asyncio.Queue()
        self._counter = 0
        # scripted final-message texts, popped in order (else DEFAULT_REPORT)
        self._scripted: list[str] = []
        self.script_by_agent: dict[str, list[str]] = {}

    async def aclose(self):
        pass

    async def list_agents(self, directory: str) -> list[dict[str, Any]]:
        return list(self.agents)

    async def create_session(self, title, directory, agent=None, model=None):
        self._counter += 1
        sid = f"ses_fake_{self._counter}"
        s = {"id": sid, "title": title, "location": {"directory": directory},
             "agent": agent, "model": model}
        self.sessions[sid] = s
        return s

    async def delete_session(self, session_id):
        self.sessions.pop(session_id, None)

    def script_next(self, text: str) -> None:
        """Queue a scripted final assistant message for the next prompt."""
        self._scripted.append(text)

    def script_agent(self, agent_key: str, texts: list[str]) -> None:
        self.script_by_agent[agent_key] = list(texts)

    async def prompt(self, session_id, text):
        self.prompts.append((session_id, text))
        agent = (self.sessions.get(session_id) or {}).get("agent")
        queued = self.script_by_agent.get(agent or "", [])
        if queued:
            reply = queued.pop(0)
        elif self._scripted:
            reply = self._scripted.pop(0)
        else:
            reply = DEFAULT_REPORT
        # newest-first message list, matching the real service
        self.messages.setdefault(session_id, []).insert(0, {
            "id": f"msg_{session_id}_{len(self.messages.get(session_id, []))}",
            "type": "assistant", "agent": agent,
            "content": [{"type": "text", "text": reply}],
        })
        await self._events.put({"type": "session.updated", "sessionID": session_id, "text": text})
        await self._events.put({"type": "session.execution.succeeded",
                                "data": {"sessionID": session_id}})
        return {"sessionID": session_id, "text": text}

    async def _request(self, method: str, path: str, **kw) -> _Resp:
        # only /api/session/{sid}/message is used by the orchestrator
        parts = [p for p in path.split("/") if p]
        if parts[:2] == ["api", "session"] and parts[-1] == "message":
            sid = parts[2]
            return _Resp({"data": self.messages.get(sid, [])})
        return _Resp({"data": {}})

    async def interrupt(self, session_id):
        pass

    async def permission_reply(self, session_id, request_id, reply):
        pass

    async def event_stream(self) -> AsyncIterator[dict[str, Any]]:
        while True:
            yield await self._events.get()

    def push_event(self, event):
        self._events.put_nowait(event)
