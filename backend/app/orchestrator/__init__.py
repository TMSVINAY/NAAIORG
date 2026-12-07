"""Autonomous orchestrator: stage driver + task dispatcher + OpenCode event consumer."""

from __future__ import annotations

from .service import start_orchestrator, stop_orchestrator  # noqa: F401
from .pubsub import bus  # noqa: F401
