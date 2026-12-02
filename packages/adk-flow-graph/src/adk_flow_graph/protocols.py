"""Interface contracts for adk-flow-graph.

These Protocols define the stable surface that orchestrator and agents
use for impact analysis, skeleton generation, and AST audit.

Implementations currently live in the main package (ast_graph.py, cpg.py)
and will be migrated into this package.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from .ast_graph import AstDiffReport, ImpactReport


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
    ) -> ImpactReport:
        """Compute impacted files, callers, tests, docs, and resources."""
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
) -> AstDiffReport:
    """Pure function: deterministic AST-level semantic audit between two code versions.

    Concrete implementation lives in ast_graph.audit_ast_diff.
    This re-export keeps the Protocol module self-contained for type checkers.
    """
    from .ast_graph import audit_ast_diff as _impl

    return _impl(base_code, new_code, file_path, allowed_dangerous_calls)
