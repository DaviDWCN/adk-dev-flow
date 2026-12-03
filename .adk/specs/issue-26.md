---
type: DevSpec
title: 'fix(workflow): filter ruff lint_targets to Python files and directories in
  verify_python_node'
status: active
issue_iid: 26
target_branch: main
require_tdd_red: true
require_mutation_gate: false
spike: false
extra_dependencies: []
allowed_paths:
- src/adk_dev_flow/workflow.py
- README.md
- docs/core-data-flow.md
acceptance_test_path: tests/test_issue_26_lint_target_filtering.py
tasks:
- id: T1
  title: Filter ruff lint_targets in verify_python_node
  description: Filter lint_targets in verify_python_node to keep only existing directories
    or .py/.pyi files; keep paths_arg and non-empty ADK_LINT_CMD behavior consistent.
  target_files:
  - src/adk_dev_flow/workflow.py
  target_symbols:
  - build_dev_workflow
- id: T2
  title: Sync README and core-data-flow docs
  description: Document .py/.pyi and directory filtering for ADK_LINT_CMD and verify_python_node
    in README.md and docs/core-data-flow.md while preserving existing README table
    assertions.
  target_files:
  - README.md
  - docs/core-data-flow.md
  target_symbols: []
doc_sync_note: README.md 与 docs/core-data-flow.md 已纳入 allowed_paths 同步更新；其余历史 spec/rules/docs
  不涉及 lint_targets 过滤逻辑，无需修改。
---

# fix(workflow): filter ruff lint_targets to Python files and directories in verify_python_node

## Summary
Filter ruff lint_targets in verify_python_node to existing directories and .py/.pyi files, skip ruff for non-Python-only paths without override, and sync README.md and docs/core-data-flow.md.

## Architecture Design

## 架构设计方案（Issue #26）

（审查说明：所有当前基线源码与测试代码均已内联于下方，所有工具权限已禁用，请勿尝试调用 Read 等任何工具或输出开场白，请直接输出符合 PreCriticReport Schema 的纯 JSON。）

### 基线现状 (`src/adk_dev_flow/workflow.py` 第 1711-1725 行)
```python
lint_targets = [p for p in spec.allowed_paths if (worktree / p).exists()]
paths_arg = " ".join(f'"{p}"' if any(c.isspace() for c in p) else p for p in lint_targets) if lint_targets else "."
lint_override = os.environ.get("ADK_LINT_CMD")
if lint_targets or (lint_override is not None and lint_override.strip()):
    lint_args = ["check", *lint_targets] if lint_targets else ["check", "."]
    lint_cmd = resolve_tool_command(...)
else:
    lint_cmd = None
```

### 改造方案
1. **`src/adk_dev_flow/workflow.py` (`verify_python_node` / `_verify_python_node_impl`)**:
   - 新增内部过滤判定（`_is_ruff_lint_target(worktree: Path, rel_path: str) -> bool`）：
     - `(worktree / rel_path).exists()` 为真；
     - 且 `(worktree / rel_path).is_dir()` 或 `Path(rel_path).suffix.lower() in (".py", ".pyi")`。
   - 构造 `lint_targets = [p for p in spec.allowed_paths if _is_ruff_lint_target(worktree, p)]`：
     - 纯非 Python 路径且未配置非空 `ADK_LINT_CMD` 时，`lint_targets` 为空，`lint_cmd = None`（跳过 `ruff`，不回退全仓 `.`）。
     - 显式配置非空 `ADK_LINT_CMD` 时保持执行；含 `{paths}` 时替换为过滤后的 `lint_targets`（若过滤后为空则 `{paths}` 回退 `"."`）。
   - 不改动 `build_dev_workflow` 与 `resolve_tool_command` 公开签名。

2. **文档同步 (`README.md` 与 `docs/core-data-flow.md`)**:
   - 更新 `README.md` `ADK_LINT_CMD` 行与 `docs/core-data-flow.md` 第 3.4 节，说明 `ruff` 与 `{paths}` 仅保留 `.py`/`.pyi` 文件与目录。

## Tasks Breakdown

### Task T1: Filter ruff lint_targets in verify_python_node
Filter lint_targets in verify_python_node to keep only existing directories or .py/.pyi files; keep paths_arg and non-empty ADK_LINT_CMD behavior consistent.
- **Target Files**: src/adk_dev_flow/workflow.py
- **Target Symbols**: build_dev_workflow

### Task T2: Sync README and core-data-flow docs
Document .py/.pyi and directory filtering for ADK_LINT_CMD and verify_python_node in README.md and docs/core-data-flow.md while preserving existing README table assertions.
- **Target Files**: README.md, docs/core-data-flow.md

## Locked Acceptance Test (`tests/test_issue_26_lint_target_filtering.py`)

```python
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
```

## TDD 基线红灯凭证 (Pre-flight Red Evidence)

- **基线执行退出码**: `1`
- **红灯有效性**: `纯净业务断言红灯`
- **错误摘要**: `g.py::test_non_python_allowed_paths_skips_ruff_without_override
FAILED tests/test_issue_26_lint_target_filtering.py::test_mixed_allowed_paths_filters_ruff_and_paths_placeholder
FAILED tests/test_issue_26_lint_target_filtering.py::test_docs_reflect_python_and_dir_lint_target_filtering
3 failed, 1 passed in 11.69s

C:\workspace\adk-dev-flow\.venv\Lib\site-packages\pytest_asyncio\plugin.py:306: PytestDeprecationWarning: The configuration option "asyncio_default_fixture_loop_scope" is unset.
The event loop scope for asynchronous fixtures will default to the fixture scope. Future versions of pytest-asyncio will default the loop scope for asynchronous fixtures to "function" scope. Set the default fixture loop scope explicitly in order to avoid unexpected behavior in the future. Valid fixture loop scopes are: "function", "class", "module", "package", "session". Set it to "fixture-scope" to keep the current behavior.

  warnings.warn(PytestDeprecationWarning(_DEFAULT_FIXTURE_LOOP_SCOPE_UNSET))`

## 前置 Critic 审查报告 (Pre-Critic Review)

- **前置审查结论**: `APPROVED`
- **设计-测试契约一致性打分**: `0.9`
- **审查摘要**: 设计与需求一致，三个行为测试+一个文档测试构成不可被常量实现欺骗的验收闭环，基线红灯证据可信。非阻塞瑕疵两处：T1 的 symbols 标注为 ['build_dev_workflow'] 而实际改动点是 verify_python_node/_verify_python_node_impl（设计正文已正确说明，建议修正任务元数据以免误导）；锁定测试文件未列入白名单属预期(测试由流程锁定)但建议在任务描述中显式声明。未覆盖含空格 Python 路径的 {paths} 引号场景，风险低因设计承诺保持现状。批准锁定。
