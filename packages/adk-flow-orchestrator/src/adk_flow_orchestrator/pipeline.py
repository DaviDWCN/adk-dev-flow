"""Assemble core, graph, sandbox, and forge without owning their behavior."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Sequence

from adk_flow_core import SpecContractProtocol, StateStore, StateStoreProtocol, attach_spec, ensure_run
from adk_flow_forge import GitForgeProtocol, NullGitForge, get_git_forge
from adk_flow_graph import CodeGraph, CodeGraphProtocol, ImpactReport
from adk_flow_sandbox import SandboxManager, SandboxManagerProtocol, WorktreeAuditResult


class DevPipeline:
    """One repository wired to the four independent modules.

    Forge detection is off unless ``detect_forge`` is true. A directory that
    is not its own git root would otherwise inherit a parent repository remote.
    An injected graph is not closed by this pipeline.
    """

    def __init__(
        self,
        repo_root: Path | str,
        *,
        store: StateStoreProtocol | None = None,
        graph: CodeGraphProtocol | None = None,
        forge: GitForgeProtocol | None = None,
        detect_forge: bool = False,
        sandbox_factory: Callable[[Path], SandboxManagerProtocol] | None = None,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.store = store if store is not None else StateStore(self.repo_root)
        self.graph = graph
        self._owns_graph = graph is None
        if forge is not None:
            self.forge = forge
        elif detect_forge:
            self.forge = get_git_forge(self.repo_root)
        else:
            self.forge = NullGitForge()
        self._sandbox_factory = sandbox_factory

    def open_run(self, run_id: str, issue_iid: int | None = None) -> dict:
        return ensure_run(self.store, run_id, issue_iid=issue_iid)

    def lock_spec(self, run_id: str, spec: SpecContractProtocol) -> bool:
        return attach_spec(self.store, run_id, spec, lock=True)

    def analyze(self, targets: Sequence[str]) -> ImpactReport:
        if self.graph is None:
            self.graph = CodeGraph(self.repo_root)
        return self.graph.analyze_impact(list(targets))

    async def audit_worktree(
        self,
        worktree: Path,
        *,
        allowed_paths: Sequence[str],
        acceptance_test_path: str,
        locked_test_sha256: str,
        locked_test_commit_sha: str,
    ) -> WorktreeAuditResult:
        factory = self._sandbox_factory or (lambda path: SandboxManager(path, self.repo_root))
        sandbox = factory(Path(worktree))
        return await sandbox.audit_changes(
            allowed_paths=allowed_paths,
            acceptance_test_path=acceptance_test_path,
            locked_test_sha256=locked_test_sha256,
            locked_test_commit_sha=locked_test_commit_sha,
        )

    def close(self) -> None:
        graph = self.graph
        if self._owns_graph and graph is not None:
            graph.close()
            self.graph = None

    def __enter__(self) -> DevPipeline:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def offline_pipeline(repo_root: Path | str, *, store: StateStoreProtocol | None = None) -> DevPipeline:
    """Pipeline that never talks to GitHub or GitLab."""
    return DevPipeline(repo_root, store=store, forge=NullGitForge())
