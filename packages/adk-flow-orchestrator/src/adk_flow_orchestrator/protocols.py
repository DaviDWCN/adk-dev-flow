"""Composition contract for the pipeline.

The orchestrator does not own state, graph, sandbox, or forge behavior.
It only sequences the protocols those packages already define.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol, Sequence, runtime_checkable

from adk_flow_core import SpecContractProtocol
from adk_flow_forge import GitForgeProtocol
from adk_flow_graph import ImpactReport
from adk_flow_sandbox import WorktreeAuditResult


@runtime_checkable
class OrchestratorProtocol(Protocol):
    """What a caller needs to open a run, lock a spec, and check a worktree."""

    repo_root: Path
    forge: GitForgeProtocol

    def open_run(self, run_id: str, issue_iid: int | None = None) -> dict[str, Any]:
        """Create the run if missing and return its record."""
        ...

    def lock_spec(self, run_id: str, spec: SpecContractProtocol) -> bool:
        """Attach a spec and move the run to SPEC_LOCKED when the status allows it."""
        ...

    def analyze(self, targets: Sequence[str]) -> ImpactReport:
        """Impact analysis for the given paths or symbols."""
        ...

    async def audit_worktree(
        self,
        worktree: Path,
        *,
        allowed_paths: Sequence[str],
        acceptance_test_path: str,
        locked_test_sha256: str,
        locked_test_commit_sha: str,
    ) -> WorktreeAuditResult:
        """Fail-closed audit of worker edits."""
        ...

    def close(self) -> None:
        """Release graph resources held by this pipeline."""
        ...
