from __future__ import annotations

import subprocess
from pathlib import Path
from unittest import mock

import pytest


def _setup_worktree(tmp_path: Path, *, with_files: bool) -> tuple[Path, str, str]:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp_path, check=True, capture_output=True)

    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "a.py").write_text("x = 1\n", encoding="utf-8")
    if with_files:
        (tmp_path / "src" / "pkg with space").mkdir(parents=True)
        (tmp_path / "src" / "pkg with space" / "c.py").write_text("z = 3\n", encoding="utf-8")
        (tmp_path / "src" / "中文目录").mkdir(parents=True)
        (tmp_path / "src" / "中文目录" / "d.py").write_text("w = 4\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    test_file = tmp_path / "tests" / "test_ab.py"
    test_code = "def test_ok():\n    assert True\n"
    test_file.write_text(test_code, encoding="utf-8")

    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=tmp_path, check=True, capture_output=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    (tmp_path / "src" / "pkg" / "a.py").write_text("x = 2\n", encoding="utf-8")
    return test_file, test_code, base_sha


@pytest.mark.asyncio
async def test_adk_lint_cmd_paths_placeholder_existing_spaced_and_unicode_paths(tmp_path: Path, monkeypatch):
    from adk_dev_flow.forge_client import NullGitForge
    from adk_dev_flow.models import AtomicTask, SpecContract
    from adk_dev_flow.state_store import StateStore
    from adk_dev_flow.subproc import CommandResult
    from adk_dev_flow.worktree_utils import compute_file_sha256
    import adk_dev_flow.workflow as wf_mod

    test_file, test_code, base_sha = _setup_worktree(tmp_path, with_files=True)
    spec = SpecContract(
        title="feat: scoped lint",
        summary="verify ADK_LINT_CMD {paths} placeholder",
        allowed_paths=[
            "src/pkg/a.py",
            "src/pkg/missing_file.py",
            "src/pkg with space/c.py",
            "src/中文目录/d.py",
        ],
        acceptance_test_path="tests/test_ab.py",
        acceptance_test_code=test_code,
        tasks=[AtomicTask(id="T1", title="t", description="d", target_files=["src/pkg/a.py"])],
    )
    store = StateStore(tmp_path)
    store.create_run("r_lint_paths", branch="main")
    store.update_run("r_lint_paths", status="RUNNING", spec_json=spec.model_dump_json())

    monkeypatch.setenv("ADK_LINT_CMD", "myruff check --select F821 {paths}")
    monkeypatch.setenv("ADK_TEST_CMD", "pytest -q {test_path}")

    captured_cmds: list[list[str]] = []
    captured_placeholders: list[dict[str, str] | None] = []
    orig_resolve = wf_mod.resolve_tool_command

    def spy_resolve(*args, **kwargs):
        if args and args[0] == "ruff":
            captured_placeholders.append(kwargs.get("placeholder_vars"))
        return orig_resolve(*args, **kwargs)

    async def fake_subproc(cmd, *, cwd=None, env=None, timeout_sec=120.0, stdin_text=None):
        captured_cmds.append(list(cmd))
        return CommandResult(returncode=0, stdout="", stderr="", timed_out=False)

    wf = wf_mod.build_dev_workflow(tmp_path, store, NullGitForge(), "r_lint_paths")
    verify_fn = wf.edges[1][0]
    assert verify_fn.__name__ == "verify_python_node"
    test_sha = compute_file_sha256(test_file)

    with (
        mock.patch.object(wf_mod, "resolve_tool_command", side_effect=spy_resolve),
        mock.patch.object(wf_mod, "run_subprocess_safe", side_effect=fake_subproc),
        mock.patch.object(
            wf_mod.pipeline,
            "audit_worktree",
            new=mock.AsyncMock(return_value=mock.Mock(ok=True, violations=[], touched_files=["src/pkg/a.py"])),
        ),
    ):
        out = await verify_fn({
            "run_id": "r_lint_paths",
            "spec": spec.model_dump(),
            "worktree": str(tmp_path),
            "base_sha": base_sha,
            "locked_test_commit_sha": base_sha,
            "locked_test_sha256": test_sha,
            "attempt": 0,
        })

    assert getattr(out, "route", None) == "passed"
    assert len(captured_placeholders) == 1
    assert captured_placeholders[0] == {
        "paths": 'src/pkg/a.py "src/pkg with space/c.py" src/中文目录/d.py'
    }
    lint_cmds = [c for c in captured_cmds if c and c[0] == "myruff"]
    assert len(lint_cmds) == 1
    assert "src/pkg/missing_file.py" not in lint_cmds[0]
    assert lint_cmds[0] == [
        "myruff",
        "check",
        "--select",
        "F821",
        "src/pkg/a.py",
        "src/pkg with space/c.py",
        "src/中文目录/d.py",
    ]


@pytest.mark.asyncio
async def test_adk_lint_cmd_empty_targets_without_placeholder_and_failure_route(tmp_path: Path, monkeypatch):
    from adk_dev_flow.forge_client import NullGitForge
    from adk_dev_flow.models import AtomicTask, SpecContract
    from adk_dev_flow.state_store import StateStore
    from adk_dev_flow.subproc import CommandResult
    from adk_dev_flow.worktree_utils import compute_file_sha256
    import adk_dev_flow.workflow as wf_mod

    test_file, test_code, base_sha = _setup_worktree(tmp_path, with_files=False)
    spec_missing = SpecContract(
        title="feat: no existing lint targets",
        summary="verify {paths} fallback to dot when no allowed_paths exist",
        allowed_paths=["src/pkg/does_not_exist.py"],
        acceptance_test_path="tests/test_ab.py",
        acceptance_test_code=test_code,
        tasks=[AtomicTask(id="T1", title="t", description="d", target_files=["src/pkg/does_not_exist.py"])],
    )
    store = StateStore(tmp_path)
    store.create_run("r_empty", branch="main")
    store.update_run("r_empty", status="RUNNING", spec_json=spec_missing.model_dump_json())

    monkeypatch.setenv("ADK_LINT_CMD", "myruff check {paths}")
    monkeypatch.setenv("ADK_TEST_CMD", "pytest -q {test_path}")

    captured: list[list[str]] = []

    async def fake_fail_lint(cmd, *, cwd=None, env=None, timeout_sec=120.0, stdin_text=None):
        captured.append(list(cmd))
        if cmd and cmd[0] == "myruff":
            return CommandResult(returncode=1, stdout="F821 error", stderr="", timed_out=False)
        return CommandResult(returncode=0, stdout="", stderr="", timed_out=False)

    wf = wf_mod.build_dev_workflow(tmp_path, store, NullGitForge(), "r_empty")
    verify_fn = wf.edges[1][0]
    assert verify_fn.__name__ == "verify_python_node"
    test_sha = compute_file_sha256(test_file)

    with (
        mock.patch.object(wf_mod, "run_subprocess_safe", side_effect=fake_fail_lint),
        mock.patch.object(
            wf_mod.pipeline,
            "audit_worktree",
            new=mock.AsyncMock(return_value=mock.Mock(ok=True, violations=[], touched_files=["src/pkg/a.py"])),
        ),
    ):
        out_fail = await verify_fn({
            "run_id": "r_empty",
            "spec": spec_missing.model_dump(),
            "worktree": str(tmp_path),
            "base_sha": base_sha,
            "locked_test_commit_sha": base_sha,
            "locked_test_sha256": test_sha,
            "attempt": 0,
        })

    assert getattr(out_fail, "route", None) == "retry"
    assert [c for c in captured if c and c[0] == "myruff"][0] == ["myruff", "check", "."]

    captured.clear()
    monkeypatch.setenv("ADK_LINT_CMD", "myruff check --no-fix")

    async def fake_ok(cmd, *, cwd=None, env=None, timeout_sec=120.0, stdin_text=None):
        captured.append(list(cmd))
        return CommandResult(returncode=0, stdout="", stderr="", timed_out=False)

    with (
        mock.patch.object(wf_mod, "run_subprocess_safe", side_effect=fake_ok),
        mock.patch.object(
            wf_mod.pipeline,
            "audit_worktree",
            new=mock.AsyncMock(return_value=mock.Mock(ok=True, violations=[], touched_files=["src/pkg/a.py"])),
        ),
    ):
        out_plain = await verify_fn({
            "run_id": "r_empty",
            "spec": spec_missing.model_dump(),
            "worktree": str(tmp_path),
            "base_sha": base_sha,
            "locked_test_commit_sha": base_sha,
            "locked_test_sha256": test_sha,
            "attempt": 0,
        })
    assert getattr(out_plain, "route", None) == "passed"
    assert [c for c in captured if c and c[0] == "myruff"][0] == ["myruff", "check", "--no-fix"]


def test_readme_documents_adk_lint_cmd_paths_placeholder():
    root = Path(__file__).resolve().parents[1]
    readme_text = (root / "README.md").read_text(encoding="utf-8")
    lint_rows = [
        line for line in readme_text.splitlines()
        if line.strip().startswith("| `ADK_LINT_CMD`") and not line.strip().startswith("<!--")
    ]
    assert len(lint_rows) == 1, f"Expected single ADK_LINT_CMD env table row, got: {lint_rows}"
    row = lint_rows[0]
    assert "{paths}" in row
    assert "allowed_paths" in row
    assert "占位符" in row
