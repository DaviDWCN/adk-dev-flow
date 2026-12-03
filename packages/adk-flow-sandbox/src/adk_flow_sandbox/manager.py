"""Thin facade over worktree helpers so callers can depend on a Protocol."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from .worktree_utils import (
    WorktreeAuditResult,
    audit_worktree_changes,
    sanitize_worktree_state,
    sync_worktree_dependencies_sync,
)


class SandboxManager:
    """Physical sandbox bound to one worktree."""

    def __init__(self, worktree: Path | str, repo_root: Path | str | None = None) -> None:
        self.worktree = Path(worktree).resolve()
        self.repo_root = Path(repo_root).resolve() if repo_root is not None else self.worktree

    async def audit_changes(
        self,
        *,
        allowed_paths: Sequence[str],
        acceptance_test_path: str,
        locked_test_sha256: str,
        locked_test_commit_sha: str,
    ) -> WorktreeAuditResult:
        return await audit_worktree_changes(
            self.worktree,
            allowed_paths=allowed_paths,
            acceptance_test_path=acceptance_test_path,
            locked_test_sha256=locked_test_sha256,
            locked_test_commit_sha=locked_test_commit_sha,
        )

    async def sanitize(self) -> None:
        await sanitize_worktree_state(self.worktree)

    def sync_dependencies(self, extra_deps: Sequence[str] = ()) -> tuple[bool, str]:
        return sync_worktree_dependencies_sync(self.worktree, self.repo_root, extra_deps)
