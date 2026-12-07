"""Shared model catalogue used by both the UI API and the OpenAI-compatible API."""

from __future__ import annotations

from typing import Any

from ..config import DEFAULT_MODEL_TIERS, get_settings


def _configured_fallback() -> list[dict[str, Any]]:
    """The explicitly configured tier models — never invented availability."""
    out = []
    for tier, full_id in DEFAULT_MODEL_TIERS.items():
        provider, _, model_id = full_id.partition("/")
        out.append({
            "id": full_id,
            "name": full_id,
            "provider": provider,
            "status": "configured",
            "type": tier,
        })
    return out


async def available_models(timeout: float = 15.0) -> dict[str, Any]:
    """Return live models from OpenCode; fall back to configured tiers if offline.

    The result is shared by ``GET /api/org/models`` and ``GET /v1/models`` so
    both surfaces report exactly the same catalogue.
    """
    try:
        from ..opencode.client import OpenCodeClient

        oc = OpenCodeClient(timeout=timeout)
        try:
            response = await oc._request("GET", "/api/model")
            data = response.json()
            items = data.get("data", data) if isinstance(data, dict) else data
            models: list[dict[str, Any]] = []
            for m in items or []:
                provider = m.get("providerID") or m.get("provider") or ""
                model_id = m.get("modelID") or m.get("id") or ""
                full_id = (
                    f"{provider}/{model_id}"
                    if provider and model_id and "/" not in model_id
                    else (model_id or m.get("id") or "")
                )
                if not full_id:
                    continue
                models.append({
                    "id": full_id,
                    "name": m.get("name") or full_id,
                    "provider": provider,
                    "status": m.get("status") or "unknown",
                    "type": m.get("type") or "",
                })
            seen: set[str] = set()
            unique = []
            for m in sorted(models, key=lambda x: (0 if x["status"] == "active" else 1, x["name"].lower())):
                if m["id"] in seen:
                    continue
                seen.add(m["id"])
                unique.append(m)
            if unique:
                return {"models": unique, "error": None, "source": "opencode"}
        finally:
            await oc.aclose()
    except Exception as e:  # noqa: BLE001 — service may be offline
        return {
            "models": _configured_fallback(),
            "error": str(e),
            "source": "configured-fallback",
        }
    return {"models": _configured_fallback(), "error": None, "source": "configured-fallback"}


def settings_info() -> dict[str, Any]:
    s = get_settings()
    return {"oc_service_url": s.oc_service_url, "configured": bool(s.oc_service_config)}
