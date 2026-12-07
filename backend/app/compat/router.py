"""OpenAI-compatible read-only model endpoints.

Some clients probe ``GET /v1/models`` on the orchestrator host. Previously the
request returned 404 because only ``/api/org/models`` existed. Both endpoints
now share the same catalogue source.
"""

from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException

from ..org.model_catalog import available_models

router = APIRouter(prefix="/v1", tags=["compat"])


@router.get("/models")
async def list_models():
    result = await available_models()
    created = int(time.time())
    return {
        "object": "list",
        "data": [
            {
                "id": m["id"],
                "object": "model",
                "created": created,
                "owned_by": m.get("provider") or "opencode",
                "name": m.get("name"),
                "status": m.get("status"),
            }
            for m in result["models"]
        ],
        "source": result["source"],
    }


@router.get("/models/{model_id:path}")
async def retrieve_model(model_id: str):
    result = await available_models()
    match = next((m for m in result["models"] if m["id"] == model_id), None)
    if match is None:
        raise HTTPException(status_code=404, detail=f"model not found: {model_id}")
    return {
        "id": match["id"],
        "object": "model",
        "created": int(time.time()),
        "owned_by": match.get("provider") or "opencode",
        "name": match.get("name"),
        "status": match.get("status"),
    }
