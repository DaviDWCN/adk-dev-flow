"""adk-flow-forge: GitHub and GitLab client for adk-dev-flow."""

from __future__ import annotations

__version__ = "0.1.0"

from .forge_client import (
    BaseGitForge,
    GitHubClient,
    GitLabClient,
    NullGitForge,
    get_git_forge,
    get_git_remote_url,
    parse_repo_from_remote,
    strip_draft_prefix,
)
from .protocols import GitForgeProtocol

__all__ = [
    "BaseGitForge",
    "GitForgeProtocol",
    "GitHubClient",
    "GitLabClient",
    "NullGitForge",
    "get_git_forge",
    "get_git_remote_url",
    "parse_repo_from_remote",
    "strip_draft_prefix",
]
