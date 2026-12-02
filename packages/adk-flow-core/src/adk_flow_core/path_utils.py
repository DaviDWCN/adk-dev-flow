"""Minimal path utilities for SpecContract validation.

Extracted from guard.py to keep adk-flow-core free of higher-level dependencies.
"""

from __future__ import annotations

from typing import Sequence

PROTECTED_PATHS: tuple[str, ...] = (
    ".gitlab-ci.yml",
    ".codebuddy",
    ".adk/state.db",
    ".adk/workflow.db",
    ".adk/workflow.db-wal",
    ".adk/workflow.db-shm",
    ".adk/workflow.db-journal",
    ".adk/env.json",
    ".adk/config.local.json",
    ".adk/exemptions.log",
    ".adk/active_run.json",
    ".adk/worktrees",
    ".adk/locks",
    "mcp.json",
    "tools/adk_dev_flow",
    ".git",
    ".gitignore",
    ".gitattributes",
    "sitecustomize.py",
    "usercustomize.py",
    "conftest.py",
    "pytest.ini",
    "pyproject.toml",
    "setup.cfg",
    "setup.py",
)


def strip_dot_slash(path: str) -> str:
    """Strip leading './' prefixes and slashes without stripping leading dots of dotfiles."""
    p = path.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/")


def is_path_under(rel_path: str, prefix: str) -> bool:
    """Directory-boundary-safe prefix check."""
    norm_rel = strip_dot_slash(rel_path).rstrip("/")
    norm_prefix = strip_dot_slash(prefix).rstrip("/")
    if not norm_prefix:
        return False
    return norm_rel == norm_prefix or norm_rel.startswith(f"{norm_prefix}/")


def is_protected_path(rel_path: str, protected: Sequence[str] = PROTECTED_PATHS) -> bool:
    """Check if a relative path is protected from modification."""
    norm = strip_dot_slash(rel_path).rstrip("/")
    for p in protected:
        if norm == p or norm.startswith(p + "/"):
            return True
    return False
