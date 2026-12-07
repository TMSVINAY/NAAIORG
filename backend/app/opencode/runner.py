"""Session runner: creates an OpenCode session for a task and drives the prompt."""

from __future__ import annotations

from typing import Any

from .client import OpenCodeClient
from ..tasks.engine import claim_execution, complete_execution, fail_execution


async def run_task(task, agent_key: str, directory: str, prompt: str,
                   model: dict[str, str], db) -> dict[str, Any]:
    oc = OpenCodeClient()
    try:
        session = await oc.create_session(title=f"task:{task.task_key}", directory=directory,
                                         agent=agent_key, model=model)
        sid = session["id"]
        exe = claim_execution(db, task, None, sid)
        try:
            result = await oc.prompt(sid, prompt)
            complete_execution(db, exe, str(result)[:2000])
            return {"session_id": sid, "status": "completed", "result": result}
        except Exception as e:  # noqa: BLE001
            fail_execution(db, exe, str(e), retry=True)
            return {"session_id": sid, "status": "failed", "error": str(e)}
    finally:
        await oc.aclose()