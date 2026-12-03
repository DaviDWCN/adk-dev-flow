"""Stable contracts for the physical sandbox.

Implementations live in this package. Callers that only need path policy
or subprocess helpers can import those functions directly.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, Sequence, runtime_checkable

from .worktree_utils import WorktreeAuditResult


@runtime_checkable
class SandboxManagerProtocol(Protocol):
    """Worktree sandbox operations used by the orchestrator."""

    worktree: Path
    repo_root: Path

    async def audit_changes(
        self,
        *,
        allowed_paths: Sequence[str],
        acceptance_test_path: str,
        locked_test_sha256: str,
        locked_test_commit_sha: str,
    ) -> WorktreeAuditResult:
        """Fail-closed audit of worker edits inside the worktree."""
        ...

    async def sanitize(self) -> None:
        """Remove stale git locks left by an interrupted run."""
        ...

    def sync_dependencies(self, extra_deps: Sequence[str] = ()) -> tuple[bool, str]:
        """Install extra dependencies into an isolated worktree venv."""
        ...
