"""Convenience helpers for agents using adk-flow-core.

These functions wrap common patterns so an agent does not have to
repeat boilerplate when working with StateStore and SpecContract.

Type hints use Protocols so callers can depend only on the contracts.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .protocols import SpecContractProtocol, StateStoreProtocol
from .state_store import RunStatus, StatusCommand


def ensure_run(
    store: StateStoreProtocol,
    run_id: str,
    *,
    issue_iid: int | None = None,
    status: str = "SPEC_DRAFTING",
    **extra: Any,
) -> dict[str, Any]:
    """Create a run if it does not exist; return the current record."""
    existing = store.get_run(run_id)
    if existing:
        return existing
    store.create_run(run_id, issue_iid=issue_iid, status=status, **extra)
    run = store.get_run(run_id)
    assert run is not None
    return run


def safe_transition(
    store: StateStoreProtocol,
    run_id: str,
    expected: list[str] | str,
    new_status: RunStatus,
    **fields: Any,
) -> bool:
    """Transition only if the current status is one of the expected values.

    Returns True on success, False if the status did not match (no exception).
    """
    if isinstance(expected, str):
        expected = [expected]
    return store.apply(
        StatusCommand(
            run_id=run_id,
            expected_statuses=tuple(expected),
            new_status=new_status,
            enforce_matrix=True,
            fields=fields,
        )
    )


def attach_spec(
    store: StateStoreProtocol,
    run_id: str,
    spec: SpecContractProtocol,
    *,
    lock: bool = False,
) -> bool:
    """Store a SpecContract on a run. Optionally transition to SPEC_LOCKED.

    Returns True if the update (and optional transition) succeeded.
    """
    fields: dict[str, Any] = {"spec_json": spec.model_dump_json()}
    if lock:
        return store.transition_run(
            run_id,
            expected_statuses=["SPEC_DRAFTING", "SPEC_DESIGNED", "TEST_GENERATED", "PRE_CRITIC_REVIEWED"],
            new_status="SPEC_LOCKED",
            **fields,
        )
    # Protocol does not declare update_run; concrete StateStore implements it.
    # Callers using only the Protocol should prefer the lock=True path or
    # call store methods directly when they hold the concrete type.
    if hasattr(store, "update_run"):
        store.update_run(run_id, **fields)  # type: ignore[attr-defined]
        return True
    return False


def load_or_create_store(repo_root: str | Path) -> StateStoreProtocol:
    """Convenience constructor that accepts str or Path.

    Returns the concrete StateStore, which satisfies StateStoreProtocol.
    """
    from .state_store import StateStore

    return StateStore(Path(repo_root))
