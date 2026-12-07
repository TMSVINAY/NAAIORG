"""Dispatch efficiency metrics read API.

Reads the per-execution facts recorded by the orchestrator (latency, queue
wait, tokens, cost, model) and returns aggregates plus a per-agent breakdown.
No new storage: this is a query layer over `task_executions`.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Agent, Task, TaskExecution, now_ms

router = APIRouter(prefix="/api/metrics", tags=["metrics"])


def _pct(values: list[int], p: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    k = (len(ordered) - 1) * p
    lower = int(k)
    upper = min(lower + 1, len(ordered) - 1)
    if lower == upper:
        return ordered[lower]
    return int(ordered[lower] + (ordered[upper] - ordered[lower]) * (k - lower))


def _avg(values: list[int]) -> float | None:
    return round(sum(values) / len(values), 1) if values else None


@router.get("/dispatch")
def dispatch_metrics(project_id: str | None = None, hours: int = 24,
                     limit: int = 20000, db: Session = Depends(get_db)):
    """Aggregated execution efficiency for the requested window.

    `hours=0` returns the whole history (bounded by `limit` rows).
    """
    query = db.query(TaskExecution).join(Task, Task.id == TaskExecution.task_id)
    if project_id:
        query = query.filter(Task.project_id == project_id)
    if hours > 0:
        query = query.filter(TaskExecution.created_at >= now_ms() - hours * 3600 * 1000)
    executions = (query.order_by(TaskExecution.created_at.desc())
                  .limit(max(1, min(limit, 100000))).all())

    latencies = [e.latency_ms for e in executions if e.latency_ms is not None]
    queue_waits = [e.queue_wait_ms for e in executions if e.queue_wait_ms is not None]
    tokens_in = sum(e.tokens_in or 0 for e in executions)
    tokens_out = sum(e.tokens_out or 0 for e in executions)
    cost = round(sum(e.cost_usd or 0.0 for e in executions), 6)
    retries = sum(1 for e in executions if (e.attempt or 1) > 1)
    rate_limited = sum(
        1 for e in executions
        if "429" in (e.error or "") or "rate limit" in (e.error or "").lower()
        or "free-limit" in (e.error or "").lower()
    )

    agents = {a.id: a for a in db.query(Agent).all()}
    buckets: dict[str, dict] = {}
    for exe in executions:
        key = exe.agent_id or "unknown"
        bucket = buckets.setdefault(key, {
            "agent_id": exe.agent_id,
            "agent": agents[key].name if key in agents else "unknown",
            "executions": 0,
            "succeeded": 0,
            "failed": 0,
            "latency_ms": [],
            "queue_wait_ms": [],
            "tokens_in": 0,
            "tokens_out": 0,
        })
        bucket["executions"] += 1
        if exe.status == "succeeded":
            bucket["succeeded"] += 1
        elif exe.status in ("failed", "interrupted"):
            bucket["failed"] += 1
        if exe.latency_ms is not None:
            bucket["latency_ms"].append(exe.latency_ms)
        if exe.queue_wait_ms is not None:
            bucket["queue_wait_ms"].append(exe.queue_wait_ms)
        bucket["tokens_in"] += exe.tokens_in or 0
        bucket["tokens_out"] += exe.tokens_out or 0

    by_agent = sorted(
        (
            {
                **bucket,
                "avg_latency_ms": _avg(bucket["latency_ms"]),
                "p95_latency_ms": _pct(bucket["latency_ms"], 0.95),
                "avg_queue_wait_ms": _avg(bucket["queue_wait_ms"]),
            }
            for bucket in buckets.values()
        ),
        key=lambda item: item["executions"],
        reverse=True,
    )
    for item in by_agent:
        item.pop("latency_ms", None)
        item.pop("queue_wait_ms", None)

    return {
        "window_hours": hours,
        "project_id": project_id,
        "executions": len(executions),
        "succeeded": sum(1 for e in executions if e.status == "succeeded"),
        "failed": sum(1 for e in executions if e.status in ("failed", "interrupted")),
        "running": sum(1 for e in executions if e.status == "running"),
        "avg_latency_ms": _avg(latencies),
        "p50_latency_ms": _pct(latencies, 0.50),
        "p95_latency_ms": _pct(latencies, 0.95),
        "avg_queue_wait_ms": _avg(queue_waits),
        "p95_queue_wait_ms": _pct(queue_waits, 0.95),
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cost_usd": cost,
        "retries": retries,
        "rate_limited_executions": rate_limited,
        "by_agent": by_agent,
    }
