"""Autonomous orchestrator: stage driver + task dispatcher + event consumer.

The heavy modules are imported lazily so that importing a leaf module (for
example ``orchestrator.lifecycle`` from the task engine) does not pull in the
whole service and create an import cycle.
"""

from __future__ import annotations

from typing import Any

_LAZY = {
    "start_orchestrator": "service",
    "stop_orchestrator": "service",
    "bus": "pubsub",
}


def __getattr__(name: str) -> Any:  # pragma: no cover - thin dispatch
    module_name = _LAZY.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    module = import_module(f".{module_name}", __name__)
    return getattr(module, name)


__all__ = ["start_orchestrator", "stop_orchestrator", "bus"]
