"""adk-flow-sandbox: worktree isolation, path policy, and subprocess helpers."""

from __future__ import annotations

__version__ = "0.1.0"

from .guard import (
    PROTECTED_PATHS,
    evaluate_bash_command,
    evaluate_file_edit,
    is_path_under,
    is_protected_path,
    normalize_relative_path,
    strip_dot_slash,
)
from .manager import SandboxManager
from .protocols import SandboxManagerProtocol
from .subproc import CommandResult, no_window_kwargs, run_subprocess_safe, run_subprocess_sync
from .worktree_utils import (
    WorktreeAuditResult,
    audit_worktree_changes,
    compute_file_sha256,
    compute_sha256_bytes,
    get_preferred_python_interpreter,
    sanitize_worktree_state,
    sync_worktree_dependencies_sync,
)

__all__ = [
    "PROTECTED_PATHS",
    "CommandResult",
    "SandboxManager",
    "SandboxManagerProtocol",
    "WorktreeAuditResult",
    "audit_worktree_changes",
    "compute_file_sha256",
    "compute_sha256_bytes",
    "evaluate_bash_command",
    "evaluate_file_edit",
    "get_preferred_python_interpreter",
    "is_path_under",
    "is_protected_path",
    "no_window_kwargs",
    "normalize_relative_path",
    "run_subprocess_safe",
    "run_subprocess_sync",
    "sanitize_worktree_state",
    "strip_dot_slash",
    "sync_worktree_dependencies_sync",
]
