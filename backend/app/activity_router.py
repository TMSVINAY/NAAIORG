"""Activity history + live stream (persisted activity_events; /api/stream SSE)."""

from __future__ import annotations

import asyncio
import json
from typing import AsyncIterator

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from .db import get_db
from .models import ActivityEvent
from .orchestrator.pubsub import bus

router = APIRouter(prefix="/api", tags=["activity"])


@router.get("/activity")
def list_activity(project_id: str | None = None, agent_id: str | None = None,
                  event_type: str | None = None, since: int | None = None,
                  until: int | None = None, limit: int = 100,
                  db: Session = Depends(get_db)):
    q = db.query(ActivityEvent)
    if project_id:
        q = q.filter(ActivityEvent.project_id == project_id)
    if agent_id:
        q = q.filter(ActivityEvent.agent_id == agent_id)
    if event_type:
        q = q.filter(ActivityEvent.type.like(f"%{event_type}%"))
    if since:
        q = q.filter(ActivityEvent.created_at >= since)
    if until:
        q = q.filter(ActivityEvent.created_at <= until)
    rows = q.order_by(ActivityEvent.seq.desc()).limit(max(1, min(limit, 1000))).all()
    return [_json(r) for r in rows]


def _json(r: ActivityEvent) -> dict:
    return {
        "id": r.id, "seq": r.seq, "type": r.type, "summary": r.summary,
        "project_id": r.project_id, "agent_id": r.agent_id, "task_id": r.task_id,
        "department_id": r.department_id, "session_id": r.session_id,
        "created_at": r.created_at, "payload": r.payload,
    }


@router.get("/stream")
async def stream(request: Request) -> StreamingResponse:
    q = bus.subscribe()

    async def gen() -> AsyncIterator[str]:
        try:
            yield ": connected\n\n"
            while not bus.closed:
                if await request.is_disconnected():
                    break
                try:
                    evt = await asyncio.wait_for(q.get(), timeout=15.0)
                    if evt is None or bus.closed:
                        break
                    yield f"event: activity\ndata: {json.dumps(evt)}\n\n"
                except asyncio.TimeoutError:
                    if bus.closed:
                        break
                    yield ": heartbeat\n\n"
                except asyncio.CancelledError:
                    # Server shutdown cancels open responses; end the stream
                    # without an ASGI error traceback.
                    break
        finally:
            bus.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream")

