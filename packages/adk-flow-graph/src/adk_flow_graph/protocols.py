"""Interface contracts for adk-flow-graph.

These Protocols define the stable surface that orchestrator and agents
use for impact analysis, skeleton generation, and AST audit.

Implementations currently live in the main package (ast_graph.py, cpg.py)
and will be migrated into this package.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class CodeGraphProtocol(Protocol):
    """Protocol for code graph operations used by the pipeline.

    An orchestrator or agent uses this to:
    - compute blast radius of a change
    - obtain type-stub skeletons for worker context
    - sync the graph from git (CAS cache)
    """

    def analyze_impact(
        self,
        target_paths_or_symbols: list[str],
        *,
        changed_lines: dict[str, list[tuple[int, int]]] | None = None,
        auto_narrow_from_git: bool = False,
    ) -> Any:
        """Compute impacted files, callers, tests, docs, and resources.

        Returns an ImpactReport-like object (concrete type defined by implementation).
        """
        ...

    def get_upstream_skeletons(
        self, target_paths_or_symbols: list[str]
    ) -> dict[str, str]:
        """Return type-stub skeletons for the given paths or symbols."""
        ...

    def sync_git(self, commit_sha: str | None = None) -> dict[str, int]:
        """Incrementally sync the graph from git objects. Returns stats."""
        ...

    def close(self) -> None:
        """Release resources (e.g. close the CAS store)."""
        ...


def audit_ast_diff(
    base_code: str,
    new_code: str,
    file_path: str = "",
    allowed_dangerous_calls: set[str] | None = None,
) -> Any:
    """Pure function: deterministic AST-level semantic audit between two code versions.

    Concrete implementation will be provided by the package.
    This stub documents the expected signature.
    """
    raise NotImplementedError("audit_ast_diff is provided by the concrete package")
