"""adk-flow-core: Core state management and contracts for adk-dev-flow.

This package provides the foundational state machine, SpecContract models,
and clear Protocol interfaces for the deterministic AI development workflow.
"""

from __future__ import annotations

__version__ = "0.1.0"

# Re-export key types for convenience
from .protocols import (
    StateStoreProtocol,
    SpecContractProtocol,
)
from .state_store import (
    RunStatus,
    StateStore,
    StatusCommand,
    is_valid_transition,
    LIFECYCLE_STEP,
    PRE_LOCK_STATUSES,
    ACTIVE_STATUSES,
)
from .models import (
    AtomicTask,
    SpecContract,
    PreCriticReport,
    ReviewVerdict,
)
from .helpers import (
    ensure_run,
    safe_transition,
    attach_spec,
    load_or_create_store,
)

__all__ = [
    "StateStoreProtocol",
    "SpecContractProtocol",
    "RunStatus",
    "StatusCommand",
    "StateStore",
    "is_valid_transition",
    "LIFECYCLE_STEP",
    "PRE_LOCK_STATUSES",
    "ACTIVE_STATUSES",
    "AtomicTask",
    "SpecContract",
    "PreCriticReport",
    "ReviewVerdict",
    "ensure_run",
    "safe_transition",
    "attach_spec",
    "load_or_create_store",
]
