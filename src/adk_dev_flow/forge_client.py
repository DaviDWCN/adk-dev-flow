"""Backward-compatible re-export. Implementation lives in adk-flow-forge."""

from adk_flow_forge.forge_client import (
    BaseGitForge,
    GitHubClient,
    GitLabClient,
    NullGitForge,
    get_git_forge,
    get_git_remote_url,
    parse_repo_from_remote,
    strip_draft_prefix,
)
from adk_flow_forge.protocols import GitForgeProtocol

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
