"""Stable contract for a Git hosting forge.

`BaseGitForge` in forge_client.py is the concrete abstract base.
This Protocol is the surface an orchestrator can depend on without inheriting.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class GitForgeProtocol(Protocol):
    """Issue and merge-request operations shared by GitHub, GitLab, and the null forge."""

    @property
    def platform_name(self) -> str:
        """'github', 'gitlab', or 'null'."""
        ...

    @property
    def enabled(self) -> bool:
        """True when credentials and a target project are configured."""
        ...

    def get_issue(self, issue_iid: int) -> dict[str, Any]:
        """Fetch one issue by number."""
        ...

    def create_issue(
        self,
        title: str,
        description: str = "",
        labels: list[str] | None = None,
    ) -> dict[str, Any]:
        """Open an issue. Returns at least iid, title, and web_url."""
        ...

    def create_or_update_mr(
        self,
        source_branch: str,
        target_branch: str,
        title: str,
        description: str,
        draft: bool = True,
    ) -> dict[str, Any]:
        """Create or update a merge request or pull request."""
        ...

    def post_mr_note(self, mr_iid: int, body: str) -> None:
        """Comment on a merge request or pull request."""
        ...

    def mark_mr_ready(self, mr_iid: int) -> dict[str, Any]:
        """Clear draft status."""
        ...
