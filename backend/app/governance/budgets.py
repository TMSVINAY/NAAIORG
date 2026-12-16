"""Budget configuration, warnings and stop decisions backed by stored usage."""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import Agent, Setting, Task, TaskExecution, now_ms

BUDGET_SETTING_KEY = "budgets"
SCOPE_KEYS = ("project", "phase", "agent", "task")
LIMIT_KEYS = ("max_cost_usd", "max_tokens", "max_executions")
DEFAULT_WARN_RATIO = 0.8


def _defaults() -> dict[str, Any]:
    return {"warn_ratio": DEFAULT_WARN_RATIO, **{scope: {} for scope in SCOPE_KEYS}}


def validate_budgets(value: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("budgets must be an object")
    warn_ratio = value.get("warn_ratio", DEFAULT_WARN_RATIO)
    try:
        warn_ratio = float(warn_ratio)
    except (TypeError, ValueError):
        raise ValueError("warn_ratio must be a number between 0 and 1")
    if not 0 < warn_ratio <= 1:
        raise ValueError("warn_ratio must be between 0 and 1")
    cleaned: dict[str, Any] = {"warn_ratio": warn_ratio}
    for scope in SCOPE_KEYS:
        items = value.get(scope, {})
        if not isinstance(items, dict):
            raise ValueError(f"{scope} budgets must be an object keyed by id or key")
        cleaned[scope] = {}
        for key, limits in items.items():
            if not isinstance(limits, dict):
                raise ValueError(f"{scope}.{key} must be an object")
            row: dict[str, float | int] = {}
            for name in LIMIT_KEYS:
                if name not in limits or limits[name] is None:
                    continue
                try:
                    number = float(limits[name])
                except (TypeError, ValueError):
                    raise ValueError(f"{scope}.{key}.{name} must be a number")
                if number < 0:
                    raise ValueError(f"{scope}.{key}.{name} must not be negative")
                row[name] = number
            cleaned[scope][str(key)] = row
    return cleaned


def get_budgets(db: Session) -> dict[str, Any]:
    row = db.get(Setting, BUDGET_SETTING_KEY)
    if row is None or not isinstance(row.value, dict):
        return _defaults()
    merged = _defaults()
    merged.update(row.value)
    for scope in SCOPE_KEYS:
        merged.setdefault(scope, {})
    return merged


def set_budgets(db: Session, value: dict[str, Any], updated_by: str) -> dict[str, Any]:
    cleaned = validate_budgets(value)
    row = db.get(Setting, BUDGET_SETTING_KEY)
    if row is None:
        row = Setting(key=BUDGET_SETTING_KEY, value={})
        db.add(row)
    row.value = cleaned
    row.updated_at = now_ms()
    row.updated_by = updated_by
    db.commit()
    return cleaned


def _usage(db: Session, *, project_id: str, phase: Optional[str] = None,
           agent_key: Optional[str] = None, task_id: Optional[str] = None) -> dict[str, float]:
    query = (
        db.query(
            func.coalesce(func.sum(TaskExecution.cost_usd), 0.0),
            func.coalesce(func.sum(func.coalesce(TaskExecution.tokens_in, 0)
                                   + func.coalesce(TaskExecution.tokens_out, 0)), 0),
            func.count(TaskExecution.id),
        )
        .join(Task, Task.id == TaskExecution.task_id)
        .filter(Task.project_id == project_id)
    )
    if phase:
        query = query.filter(Task.phase == phase)
    if agent_key:
        query = query.join(Agent, Agent.id == TaskExecution.agent_id).filter(Agent.agent_key == agent_key)
    if task_id:
        query = query.filter(TaskExecution.task_id == task_id)
    cost, tokens, executions = query.one()
    return {
        "cost_usd": float(cost or 0.0),
        "tokens": int(tokens or 0),
        "executions": int(executions or 0),
    }


def evaluate_budgets(
    db: Session,
    *,
    project_id: str,
    phase: Optional[str] = None,
    agent_key: Optional[str] = None,
    task_id: Optional[str] = None,
) -> dict[str, Any]:
    """Compare stored execution usage with configured project/phase/agent/task limits."""
    config = get_budgets(db)
    warn_ratio = float(config.get("warn_ratio", DEFAULT_WARN_RATIO))
    scope_values = {
        "project": project_id,
        "phase": phase,
        "agent": agent_key,
        "task": task_id,
    }
    warnings: list[dict[str, Any]] = []
    breaches: list[dict[str, Any]] = []
    scopes: dict[str, Any] = {}
    for scope, key in scope_values.items():
        if not key:
            continue
        limits = (config.get(scope) or {}).get(str(key))
        if not limits:
            continue
        usage = _usage(
            db, project_id=project_id,
            phase=phase if scope == "phase" else None,
            agent_key=agent_key if scope == "agent" else None,
            task_id=task_id if scope == "task" else None,
        )
        measured = {
            "max_cost_usd": usage["cost_usd"],
            "max_tokens": usage["tokens"],
            "max_executions": usage["executions"],
        }
        scopes[scope] = {"key": str(key), "usage": usage, "limits": limits}
        for limit_name, current in measured.items():
            limit = limits.get(limit_name)
            if limit is None:
                continue
            if limit == 0 or current >= limit:
                breaches.append({
                    "scope": scope, "key": str(key), "limit": limit_name,
                    "current": current, "maximum": limit, "status": "stop",
                })
            elif limit > 0 and current / limit >= warn_ratio:
                warnings.append({
                    "scope": scope, "key": str(key), "limit": limit_name,
                    "current": current, "maximum": limit,
                    "ratio": round(current / limit, 3), "status": "warning",
                })
    status = "stop" if breaches else ("warning" if warnings else "ok")
    return {
        "status": status,
        "warnings": warnings,
        "breaches": breaches,
        "scopes": scopes,
        "warn_ratio": warn_ratio,
    }
