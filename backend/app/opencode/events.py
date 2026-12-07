"""SSE event bridge: re-streams OpenCode /api/event to orchestrator clients."""

from __future__ import annotations

import json
from typing import AsyncIterator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from .client import OpenCodeClient

router = APIRouter(prefix="/api/bridge", tags=["bridge"])


async def opencode_event_stream() -> AsyncIterator[str]:
    oc = OpenCodeClient()
    try:
        async for evt in oc.event_stream():
            yield f"data: {json.dumps(evt)}\n\n"
    finally:
        await oc.aclose()


@router.get("/events")
async def bridge_events(request: Request):
    return StreamingResponse(opencode_event_stream(), media_type="text/event-stream")