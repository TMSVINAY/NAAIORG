"""Phase 0 governance: stop switch, audit chain, encrypted secrets, backups."""

from .router import router as governance_router
from .state import get_emergency_state, is_emergency_stopped, set_emergency_stop

__all__ = [
    "governance_router",
    "get_emergency_state",
    "is_emergency_stopped",
    "set_emergency_stop",
]
