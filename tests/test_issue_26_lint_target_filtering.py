from __future__ import annotations

import subprocess
from pathlib import Path
from unittest import mock

import pytest


def _init_sample_repo(tmp_path: Path) -> tuple[Path, str, str]:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp_path, check=True, capture_output=True)

    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "subpkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "src" / "pkg" / "stub.pyi").write_text("x: int\n", encoding="utf-8")
    (tmp_path / "src" / "pkg" / "UPPER.PY").write_text("U = 1\n", encoding="utf-8")
    (tmp_path / "src" / "subpkg" / "b.py").write_text("y = 2\n", encoding="utf-8")
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "test.yml").write_text("name: CI\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    (tmp_path / "ruff.toml").write_text("line-length = 100\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    test_file = tmp_path / "tests" / "test_ok.py"
    test_code = "def test_ok():\n    assert True\n"
    test_file.write_text(test_code, encoding="utf-8")

    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=tmp_path, check=True, capture_output=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()
    return test_file, test_code, base_sha


@pytest.mark.asyncio
async def test_non_python_allowed_paths_skips_ruff_without_override(tmp_path: Path, monkeypatch):
    from adk_dev_flow.forge_client import NullGitForge
    from adk_dev_flow.models import AtomicTask, SpecContract
    from adk_dev_flow.state_store import StateStore
    from adk_dev_flow.subproc import CommandResult
    from adk_dev_flow.worktree_utils import compute_file_sha256
    import adk_dev_flow.workflow as wf_mod

    test_file, test_code, base_sha = _init_sample_repo(tmp_path)
    spec = SpecContract(
        title="docs: update workflow and readme",
        summary="non-python paths should not invoke ruff",
        allowed_paths=[".github/workflows/test.yml", "README.md", "ruff.toml"],
        acceptance_test_path="tests/test_ok.py",
        acceptance_test_code=test_code,
        tasks=[AtomicTask(id="T1", title="docs", description="update", target_files=["README.md"])],
    )
    store = StateStore(tmp_path)
    store.create_run("r_non_py", branch="main")
    store.update_run("r_non_py", status="RUNNING", spec_json=spec.model_dump_json())

    monkeypatch.delenv("ADK_LINT_CMD", raising=False)
    monkeypatch.setenv("ADK_TEST_CMD", "pytest -q {test_path}")

    resolved_ruff_calls: list[list[str]] = []
    executed_cmds: list[list[str]] = []
    orig_resolve = wf_mod.resolve_tool_command

    def spy_resolve(tool_name: str, default_args: list[str], **kwargs):
        if tool_name == "ruff":
            resolved_ruff_calls.append(list(default_args))
            return ["fake-ruff", *default_args]
        return orig_resolve(tool_name, default_args, **kwargs)

    async def fake_subproc(cmd, *, cwd=None, env=None, timeout_sec=120.0, stdin_text=None):
        executed_cmds.append(list(cmd))
        if cmd and cmd[0] == "fake-ruff":
            return CommandResult(returncode=1, stdout="invalid-syntax on yaml", stderr="", timed_out=False)
        return CommandResult(returncode=0, stdout="", stderr="", timed_out=False)

    wf = wf_mod.build_dev_workflow(tmp_path, store, NullGitForge(), "r_non_py")
    verify_fn = next(edge[0] for edge in wf.edges if getattr(edge[0], "__name__", "") == "verify_python_node")
    test_sha = compute_file_sha256(test_file)

    with (
        mock.patch.object(wf_mod, "resolve_tool_command", side_effect=spy_resolve),
        mock.patch.object(wf_mod, "run_subprocess_safe", side_effect=fake_subproc),
        mock.patch.object(
            wf_mod.pipeline,
            "audit_worktree",
            new=mock.AsyncMock(return_value=mock.Mock(ok=True, violations=[], touched_files=["README.md"])),
        ),
    ):
        out = await verify_fn({
            "run_id": "r_non_py",
            "spec": spec.model_dump(),
            "worktree": str(tmp_path),
            "base_sha": base_sha,
            "locked_test_commit_sha": base_sha,
            "locked_test_sha256": test_sha,
            "attempt": 0,
        })

    assert out.actions.route == "passed"
    assert resolved_ruff_calls == []
    assert [c for c in executed_cmds if c and c[0] == "fake-ruff"] == []

    # When ADK_LINT_CMD explicitly uses {paths} on non-python-only paths, {paths} falls back to '.'
    monkeypatch.setenv("ADK_LINT_CMD", "myruff check {paths}")
    executed_cmds.clear()
    with (
        mock.patch.object(wf_mod, "run_subprocess_safe", side_effect=fake_subproc),
        mock.patch.object(
            wf_mod.pipeline,
            "audit_worktree",
            new=mock.AsyncMock(return_value=mock.Mock(ok=True, violations=[], touched_files=["README.md"])),
        ),
    ):
        out_override = await verify_fn({
            "run_id": "r_non_py",
            "spec": spec.model_dump(),
            "worktree": str(tmp_path),
            "base_sha": base_sha,
            "locked_test_commit_sha": base_sha,
            "locked_test_sha256": test_sha,
            "attempt": 0,
        })
    assert out_override.actions.route == "passed"
    assert [c for c in executed_cmds if c and c[0] == "myruff"] == [["myruff", "check", "."]]


@pytest.mark.asyncio
async def test_mixed_allowed_paths_filters_ruff_and_paths_placeholder(tmp_path: Path, monkeypatch):
    from adk_dev_flow.forge_client import NullGitForge
    from adk_dev_flow.models import AtomicTask, SpecContract
    from adk_dev_flow.state_store import StateStore
    from adk_dev_flow.subproc import CommandResult
    from adk_dev_flow.worktree_utils import compute_file_sha256
    import adk_dev_flow.workflow as wf_mod

    test_file, test_code, base_sha = _init_sample_repo(tmp_path)
    spec = SpecContract(
        title="feat: mixed allowed paths",
        summary="filter ruff targets to python files and directories",
        allowed_paths=[
            "src/pkg/a.py",
            "src/pkg/stub.pyi",
            "src/pkg/UPPER.PY",
            "src/subpkg",
            "README.md",
            ".github/workflows/test.yml",
            "ruff.toml",
            "src/pkg/missing.py",
        ],
        acceptance_test_path="tests/test_ok.py",
        acceptance_test_code=test_code,
        tasks=[AtomicTask(id="T1", title="edit", description="edit", target_files=["src/pkg/a.py"])],
    )
    store = StateStore(tmp_path)
    store.create_run("r_mixed", branch="main")
    store.update_run("r_mixed", status="RUNNING", spec_json=spec.model_dump_json())

    monkeypatch.delenv("ADK_LINT_CMD", raising=False)
    monkeypatch.setenv("ADK_TEST_CMD", "pytest -q {test_path}")

    captured_default_args: list[list[str]] = []
    captured_placeholders: list[dict[str, str] | None] = []
    executed_cmds: list[list[str]] = []
    orig_resolve = wf_mod.resolve_tool_command

    def spy_resolve(tool_name: str, default_args: list[str], **kwargs):
        if tool_name == "ruff":
            captured_default_args.append(list(default_args))
            captured_placeholders.append(kwargs.get("placeholder_vars"))
            if kwargs.get("env_override"):
                return orig_resolve(tool_name, default_args, **kwargs)
            return ["fake-ruff", *default_args]
        return orig_resolve(tool_name, default_args, **kwargs)

    async def fake_subproc(cmd, *, cwd=None, env=None, timeout_sec=120.0, stdin_text=None):
        executed_cmds.append(list(cmd))
        return CommandResult(returncode=0, stdout="", stderr="", timed_out=False)

    wf = wf_mod.build_dev_workflow(tmp_path, store, NullGitForge(), "r_mixed")
    verify_fn = next(edge[0] for edge in wf.edges if getattr(edge[0], "__name__", "") == "verify_python_node")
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
        out_default = await verify_fn({
            "run_id": "r_mixed",
            "spec": spec.model_dump(),
            "worktree": str(tmp_path),
            "base_sha": base_sha,
            "locked_test_commit_sha": base_sha,
            "locked_test_sha256": test_sha,
            "attempt": 0,
        })

    expected_targets = ["src/pkg/a.py", "src/pkg/stub.pyi", "src/pkg/UPPER.PY", "src/subpkg"]
    assert out_default.actions.route == "passed"
    assert captured_default_args == [["check", *expected_targets]]
    assert captured_placeholders == [{"paths": " ".join(expected_targets)}]

    executed_cmds.clear()
    monkeypatch.setenv("ADK_LINT_CMD", "myruff check {paths}")
    with (
        mock.patch.object(wf_mod, "resolve_tool_command", side_effect=spy_resolve),
        mock.patch.object(wf_mod, "run_subprocess_safe", side_effect=fake_subproc),
        mock.patch.object(
            wf_mod.pipeline,
            "audit_worktree",
            new=mock.AsyncMock(return_value=mock.Mock(ok=True, violations=[], touched_files=["src/pkg/a.py"])),
        ),
    ):
        out_override = await verify_fn({
            "run_id": "r_mixed",
            "spec": spec.model_dump(),
            "worktree": str(tmp_path),
            "base_sha": base_sha,
            "locked_test_commit_sha": base_sha,
            "locked_test_sha256": test_sha,
            "attempt": 0,
        })

    assert out_override.actions.route == "passed"
    lint_cmds = [c for c in executed_cmds if c and c[0] == "myruff"]
    assert lint_cmds == [["myruff", "check", *expected_targets]]


@pytest.mark.asyncio
async def test_explicit_lint_cmd_without_paths_still_runs_for_non_python_targets(tmp_path: Path, monkeypatch):
    from adk_dev_flow.forge_client import NullGitForge
    from adk_dev_flow.models import AtomicTask, SpecContract
    from adk_dev_flow.state_store import StateStore
    from adk_dev_flow.subproc import CommandResult
    from adk_dev_flow.worktree_utils import compute_file_sha256
    import adk_dev_flow.workflow as wf_mod

    test_file, test_code, base_sha = _init_sample_repo(tmp_path)
    spec = SpecContract(
        title="docs: explicit global lint",
        summary="explicit ADK_LINT_CMD without {paths} keeps running",
        allowed_paths=["README.md"],
        acceptance_test_path="tests/test_ok.py",
        acceptance_test_code=test_code,
        tasks=[AtomicTask(id="T1", title="docs", description="update", target_files=["README.md"])],
    )
    store = StateStore(tmp_path)
    store.create_run("r_explicit", branch="main")
    store.update_run("r_explicit", status="RUNNING", spec_json=spec.model_dump_json())

    monkeypatch.setenv("ADK_LINT_CMD", "myruff check --no-fix")
    monkeypatch.setenv("ADK_TEST_CMD", "pytest -q {test_path}")

    executed_cmds: list[list[str]] = []

    async def fake_subproc(cmd, *, cwd=None, env=None, timeout_sec=120.0, stdin_text=None):
        executed_cmds.append(list(cmd))
        return CommandResult(returncode=0, stdout="", stderr="", timed_out=False)

    wf = wf_mod.build_dev_workflow(tmp_path, store, NullGitForge(), "r_explicit")
    verify_fn = next(edge[0] for edge in wf.edges if getattr(edge[0], "__name__", "") == "verify_python_node")
    test_sha = compute_file_sha256(test_file)

    with (
        mock.patch.object(wf_mod, "run_subprocess_safe", side_effect=fake_subproc),
        mock.patch.object(
            wf_mod.pipeline,
            "audit_worktree",
            new=mock.AsyncMock(return_value=mock.Mock(ok=True, violations=[], touched_files=["README.md"])),
        ),
    ):
        out = await verify_fn({
            "run_id": "r_explicit",
            "spec": spec.model_dump(),
            "worktree": str(tmp_path),
            "base_sha": base_sha,
            "locked_test_commit_sha": base_sha,
            "locked_test_sha256": test_sha,
            "attempt": 0,
        })

    assert out.actions.route == "passed"
    assert [c for c in executed_cmds if c and c[0] == "myruff"] == [["myruff", "check", "--no-fix"]]


def test_docs_reflect_python_and_dir_lint_target_filtering():
    root = Path(__file__).resolve().parents[1]
    readme_text = (root / "README.md").read_text(encoding="utf-8")
    lint_rows = [
        line for line in readme_text.splitlines()
        if line.strip().startswith("| `ADK_LINT_CMD`") and not line.strip().startswith("<!--")
    ]
    assert len(lint_rows) == 1
    assert ".py" in lint_rows[0] and ".pyi" in lint_rows[0] and "目录" in lint_rows[0]

    core_doc = (root / "docs" / "core-data-flow.md").read_text(encoding="utf-8")
    sec_34 = core_doc.split("### 3.4", 1)[1].split("### 3.5", 1)[0]
    assert ".py" in sec_34 and ".pyi" in sec_34 and "目录" in sec_34
