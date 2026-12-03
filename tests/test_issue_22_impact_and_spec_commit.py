from __future__ import annotations

import subprocess
from pathlib import Path
from unittest import mock

import pytest


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)


def test_flow_analyze_impact_flattens_top_level_keys_with_skeletons(tmp_path: Path):
    from adk_dev_flow.forge_client import NullGitForge
    from adk_dev_flow.mcp_server import FlowService
    from adk_dev_flow.state_store import StateStore

    _init_git_repo(tmp_path)
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "src" / "pkg" / "core.py").write_text(
        "def compute(x: int) -> int:\n    return x + 1\n", encoding="utf-8"
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_core.py").write_text(
        "from pkg.core import compute\n\ndef test_c():\n    assert compute(1) == 2\n",
        encoding="utf-8",
    )
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "arch.md").write_text(
        "---\ntype: ArchitectureDoc\ntitle: Arch\nstatus: active\ncode_refs:\n  - src/pkg/core.py\n---\n# Arch\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)

    svc = FlowService(tmp_path, StateStore(tmp_path), NullGitForge())
    res_flat = svc.flow_analyze_impact(target_paths=["src/pkg/core.py"], include_skeletons=False)
    res_skel = svc.flow_analyze_impact(target_paths=["src/pkg/core.py"], include_skeletons=True)

    assert "docs/arch.md" in res_flat["impacted_docs"]
    for key in (
        "impacted_docs",
        "suggested_allowed_paths",
        "focused_allowed_paths",
        "impacted_production_files",
        "impacted_test_files",
    ):
        assert key in res_skel, f"Missing top-level key {key!r} when include_skeletons=True"
        assert res_skel[key] == res_flat[key]

    assert "impact" in res_skel and isinstance(res_skel["impact"], dict)
    assert "target_skeletons" in res_skel and "src/pkg/core.py" in res_skel["target_skeletons"]


@pytest.mark.asyncio
async def test_save_and_commit_spec_in_worktree_skips_noop_commit(tmp_path: Path):
    import adk_dev_flow.workflow as wf_mod
    from adk_dev_flow.models import AtomicTask, SpecContract

    _init_git_repo(tmp_path)
    (tmp_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)

    spec = SpecContract(
        issue_iid=22,
        title="feat: demo spec",
        summary="initial summary",
        allowed_paths=["src/a.py"],
        acceptance_test_path="tests/test_a.py",
        acceptance_test_code="def test_a():\n    assert True\n",
        tasks=[AtomicTask(id="T1", title="t", description="d", target_files=["src/a.py"])],
    )

    # First save -> creates commit
    ok1, path1 = await wf_mod.save_and_commit_spec_in_worktree(spec, tmp_path, "run220001")
    assert ok1 is True and path1.is_file()
    cnt1 = int(
        subprocess.check_output(["git", "rev-list", "--count", "HEAD"], cwd=tmp_path, text=True).strip()
    )
    assert cnt1 == 2

    # Second save with identical spec -> skips git commit completely
    git_calls: list[list[str]] = []
    orig_git = wf_mod._git

    async def spy_git(args, cwd, timeout_sec=None):
        git_calls.append(list(args))
        return await orig_git(args, cwd, timeout_sec=timeout_sec)

    with mock.patch.object(wf_mod, "_git", side_effect=spy_git):
        ok2, path2 = await wf_mod.save_and_commit_spec_in_worktree(spec, tmp_path, "run220001")

    assert ok2 is True and path2 == path1
    assert not any(c and c[0] == "commit" for c in git_calls), f"Unexpected git commit on no-op: {git_calls}"
    cnt2 = int(
        subprocess.check_output(["git", "rev-list", "--count", "HEAD"], cwd=tmp_path, text=True).strip()
    )
    assert cnt2 == 2

    # Third save with updated summary -> creates a new commit
    spec_updated = spec.model_copy(update={"summary": "updated summary"})
    ok3, _ = await wf_mod.save_and_commit_spec_in_worktree(spec_updated, tmp_path, "run220001")
    assert ok3 is True
    cnt3 = int(
        subprocess.check_output(["git", "rev-list", "--count", "HEAD"], cwd=tmp_path, text=True).strip()
    )
    assert cnt3 == 3
