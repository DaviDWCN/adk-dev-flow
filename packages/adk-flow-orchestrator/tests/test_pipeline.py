"""Composition tests. No network and no Google ADK."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

from adk_flow_core import AtomicTask, SpecContract
from adk_flow_forge import NullGitForge
from adk_flow_orchestrator import DevPipeline, OrchestratorProtocol, offline_pipeline
from adk_flow_sandbox import compute_file_sha256


def _spec() -> SpecContract:
    return SpecContract(
        title="compose",
        summary="wire the four modules",
        allowed_paths=["src"],
        acceptance_test_path="tests/test_ok.py",
        acceptance_test_code="def test_ok():\n    assert True\n",
        tasks=[AtomicTask(id="T1", title="add", description="add value", target_files=["src/app.py"])],
    )


def test_open_and_lock(tmp_path: Path) -> None:
    pipe = offline_pipeline(tmp_path)
    assert isinstance(pipe, OrchestratorProtocol)
    assert isinstance(pipe.forge, NullGitForge)
    run = pipe.open_run("r1", issue_iid=4)
    assert run["status"] == "SPEC_DRAFTING"
    assert pipe.lock_spec("r1", _spec()) is True
    assert pipe.store.get_run("r1")["status"] == "SPEC_LOCKED"
    pipe.close()


def test_analyze_uses_graph(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text("def value() -> int:\n    return 1\n", encoding="utf-8")
    pipe = offline_pipeline(tmp_path)
    report = pipe.analyze(["src/app.py"])
    assert any(path.endswith("src/app.py") for path in report.target_paths)
    pipe.close()


def test_audit_rejects_file_outside_allowlist(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "src").mkdir()
    test_file = tmp_path / "tests" / "test_ok.py"
    test_file.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    digest = compute_file_sha256(test_file)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)
    locked = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()
    (tmp_path / "secret.py").write_text("x = 1\n", encoding="utf-8")

    pipe = DevPipeline(tmp_path, forge=NullGitForge())
    report = asyncio.run(
        pipe.audit_worktree(
            tmp_path,
            allowed_paths=["src"],
            acceptance_test_path="tests/test_ok.py",
            locked_test_sha256=digest,
            locked_test_commit_sha=locked,
        )
    )
    assert report.ok is False
    assert any("secret.py" in item for item in report.violations)
    pipe.close()


def test_default_forge_ignores_parent_repository(tmp_path: Path) -> None:
    pipe = DevPipeline(tmp_path)
    assert isinstance(pipe.forge, NullGitForge)
    pipe.close()


def test_lock_without_run_fails(tmp_path: Path) -> None:
    pipe = offline_pipeline(tmp_path)
    assert pipe.lock_spec("missing", _spec()) is False
    pipe.close()


def test_close_does_not_close_injected_graph(tmp_path: Path) -> None:
    class _Graph:
        def __init__(self) -> None:
            self.closed = False

        def analyze_impact(self, targets, **kwargs):
            from adk_flow_graph import ImpactReport

            return ImpactReport(target_paths=list(targets))

        def close(self) -> None:
            self.closed = True

    graph = _Graph()
    pipe = DevPipeline(tmp_path, graph=graph)
    pipe.analyze(["src/app.py"])
    pipe.close()
    assert graph.closed is False


def test_context_manager_closes_owned_graph(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text("def value() -> int:\n    return 1\n", encoding="utf-8")
    with offline_pipeline(tmp_path) as pipe:
        pipe.analyze(["src/app.py"])
        assert pipe.graph is not None
    assert pipe.graph is None


def test_sandbox_factory_is_used(tmp_path: Path) -> None:
    from adk_flow_sandbox import WorktreeAuditResult

    seen: list[Path] = []

    class _Sandbox:
        def __init__(self, worktree: Path) -> None:
            self.worktree = worktree

        async def audit_changes(self, **kwargs):
            seen.append(self.worktree)
            return WorktreeAuditResult(ok=True)

    pipe = DevPipeline(tmp_path, sandbox_factory=_Sandbox)
    report = asyncio.run(
        pipe.audit_worktree(
            tmp_path,
            allowed_paths=["src"],
            acceptance_test_path="tests/test_ok.py",
            locked_test_sha256="abc",
            locked_test_commit_sha="def",
        )
    )
    assert report.ok is True
    assert seen == [tmp_path]
    pipe.close()


def test_analyze_syncs_injected_graph(tmp_path: Path) -> None:
    from adk_flow_graph import ImpactReport

    class _Graph:
        def __init__(self) -> None:
            self.synced = False

        def analyze_impact(self, targets, **kwargs):
            return ImpactReport(target_paths=list(targets))

        def sync_working_tree(self) -> None:
            self.synced = True

        def close(self) -> None:
            pass

    graph = _Graph()
    pipe = DevPipeline(tmp_path, graph=graph)
    pipe.analyze(["src/app.py"], sync_working_tree=True)
    assert graph.synced is True
    pipe.close()


def test_lock_spec_respects_transition_matrix(tmp_path: Path) -> None:
    pipe = offline_pipeline(tmp_path)
    pipe.open_run("r1")
    assert pipe.lock_spec("r1", _spec(), enforce_matrix=True, expected_statuses=("SPEC_DRAFTING",))
    assert pipe.lock_spec("r1", _spec(), enforce_matrix=True, expected_statuses=("SPEC_DRAFTING",)) is False
    pipe.close()
