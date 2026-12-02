"""Convenience helpers for agents using adk-flow-core.

These functions wrap common patterns so an agent does not have to
repeat boilerplate when working with StateStore and SpecContract.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .models import SpecContract
from .state_store import StateStore, RunStatus


def ensure_run(
    store: StateStore,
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
    store: StateStore,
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
    return store.transition_run(
        run_id,
        expected_statuses=expected,
        new_status=new_status,
        **fields,
    )


def attach_spec(
    store: StateStore,
    run_id: str,
    spec: SpecContract,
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
    store.update_run(run_id, **fields)
    return True


def load_or_create_store(repo_root: str | Path) -> StateStore:
    """Convenience constructor that accepts str or Path."""
    return StateStore(Path(repo_root))
