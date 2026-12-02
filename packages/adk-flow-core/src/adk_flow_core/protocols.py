"""Interface contracts (Protocols) for adk-flow-core.

These Protocols define the stable contracts that other modules and external
agents depend on. Implementations live in state_store.py and models.py.

Design notes:
- Use Protocol so callers do not need to inherit from concrete classes.
- runtime_checkable allows isinstance checks when needed.
- Keep the surface small and focused on what an agent or orchestrator actually needs.
"""

from __future__ import annotations

from typing import Any, Protocol, Sequence, runtime_checkable

from .state_store import RunStatus


@runtime_checkable
class StateStoreProtocol(Protocol):
    """Protocol for workflow state persistence and CAS transitions.

    An agent or orchestrator uses this to:
    - create a run
    - transition status with compare-and-swap
    - read current state
    - attach pre-lock evidence
    - record attempt logs for self-heal

    Implementations must support atomic compare-and-swap status transitions
    and prelock evidence merging.
    """

    def create_run(
        self,
        run_id: str,
        issue_iid: int | None = None,
        status: str = "SPEC_DRAFTING",
        branch: str | None = None,
        evidence_type: str = "pipeline",
        spec_json: str | None = None,
    ) -> None:
        """Create a new workflow run."""
        ...

    def transition_run(
        self,
        run_id: str,
        *,
        expected_statuses: Sequence[str],
        new_status: RunStatus,
        enforce_matrix: bool = False,
        **fields: Any,
    ) -> bool:
        """Atomic CAS transition. Returns True if the transition succeeded."""
        ...

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        """Retrieve run record by ID. Returns None if not found."""
        ...

    def merge_prelock_data(self, run_id: str, **entries: Any) -> dict[str, Any]:
        """Merge non-None evidence keys into prelock_json and return the updated dict."""
        ...

    def log_attempt(
        self,
        run_id: str,
        attempt: int,
        *,
        err_sig: str | None = None,
        combined_err: str | None = None,
        worker_summary: str | None = None,
        changed_files: list[str] | None = None,
    ) -> None:
        """Persist per-round self-heal evidence."""
        ...

    def get_active_runs(self) -> list[dict[str, Any]]:
        """List currently active runs (not terminal)."""
        ...

    def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        """List recent runs (most recently updated first)."""
        ...


@runtime_checkable
class SpecContractProtocol(Protocol):
    """Protocol for a locked specification contract.

    An agent uses this to:
    - read the locked acceptance test and allowed paths
    - serialize the contract to OKF Markdown for git storage
    - reconstruct a contract from an OKF file

    Concrete implementation is SpecContract (Pydantic).
    """

    issue_iid: int | None
    title: str
    summary: str
    allowed_paths: list[str]
    acceptance_test_path: str
    acceptance_test_code: str
    require_tdd_red: bool
    tasks: list[Any]
    design_doc: str | None

    def to_okf_markdown(self) -> str:
        """Serialize this contract to an OKF Markdown document with YAML frontmatter."""
        ...

    @classmethod
    def from_okf_markdown(cls, text_or_path: str) -> SpecContractProtocol:
        """Parse an OKF Markdown document (string or path) into a validated contract."""
        ...
