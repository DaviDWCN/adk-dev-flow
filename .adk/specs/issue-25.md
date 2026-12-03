---
type: DevSpec
title: 'feat(workflow): support {paths} placeholder in ADK_LINT_CMD'
status: active
issue_iid: 25
target_branch: main
require_tdd_red: true
require_mutation_gate: false
spike: false
extra_dependencies: []
allowed_paths:
- src/adk_dev_flow/workflow.py
- README.md
acceptance_test_path: tests/test_issue_25_lint_paths_placeholder.py
tasks:
- id: T1
  title: 在 verify_python_node 为 ADK_LINT_CMD 传入 {paths}
  description: '在 src/adk_dev_flow/workflow.py::verify_python_node 中构造带空格引号保护的 paths
    变量并通过 placeholder_vars={''paths'': ...} 传给 resolve_tool_command。'
  target_files:
  - src/adk_dev_flow/workflow.py
  target_symbols:
  - build_dev_workflow
- id: T2
  title: 同步更新 README.md 中 ADK_LINT_CMD 文档说明
  description: 在 README.md 环境变量表中补充 ADK_LINT_CMD 支持 {paths} 占位符。
  target_files:
  - README.md
  target_symbols: []
doc_sync_note: README.md 已纳入 allowed_paths 与 T2 同步更新 ADK_LINT_CMD {paths} 占位符说明；其余
  docs/* 仅因文件级 code_refs 命中且无契约变化。
---

# feat(workflow): support {paths} placeholder in ADK_LINT_CMD

## Summary
在 verify_python_node 为 ADK_LINT_CMD 传入 placeholder_vars={'paths': ...} 以支持按 allowed_paths 缩窄自定义 lint 扫描范围，并同步更新 README.md 说明。

## Architecture Design

# Issue #25 架构设计方案：为 `ADK_LINT_CMD` 支持 `{paths}` 占位符按白名单缩窄扫描

## 1. 动机（来自 Issue #21 真机实践）
在 `src/adk_dev_flow/workflow.py::verify_python_node` 中，`ADK_TEST_CMD` 支持 `{test_path}` 占位符，而 `ADK_LINT_CMD` 调用 `resolve_tool_command(...)` 时未传 `placeholder_vars`。当用户自定义 `ADK_LINT_CMD`（例如 `ruff check --select F821 {paths}`）时无法替换白名单路径，若不写路径则会误扫整个仓库（触发白名单外文件报错导致工兵误熔断）。

## 2. 白名单与文档收敛依据
`CodeGraph` 影响面分析列出的其他 `src/` / `scripts/` / `tests/` 文件及 `docs/*` 仅因文件级 `code_refs` 或调用 `build_dev_workflow` 而命中；`build_dev_workflow` 函数签名与未配置 `{paths}` 时的默认行为 100% 不变，仅 `verify_python_node` 新增 `ADK_LINT_CMD` 的 `{paths}` 占位符替换并同步更新 `README.md` 环境变量表。

## 3. 修改方案
1. `src/adk_dev_flow/workflow.py::verify_python_node`：从 `lint_targets`（`allowed_paths` 中在 `worktree` 实际存在的路径）构造 `paths` 字符串：若某路径包含空白字符则用双引号包裹（`f'"{p}"'`，与 `resolve_tool_command` 在 Windows `shlex.split(..., posix=False)` 下逐段剥离双引号以及 POSIX `shlex.split` 解析一致），以空格拼接；若 `lint_targets` 为空则回退为 `"."`。随后通过 `placeholder_vars={"paths": paths_arg}` 传入 `resolve_tool_command("ruff", lint_args, ..., placeholder_vars=...)`。
2. `README.md` 第 7 节环境变量表中为 `ADK_LINT_CMD` 补充 `支持 {paths} 占位符` 说明，与 `ADK_TEST_CMD` 对齐。

## Tasks Breakdown

### Task T1: 在 verify_python_node 为 ADK_LINT_CMD 传入 {paths}
在 src/adk_dev_flow/workflow.py::verify_python_node 中构造带空格引号保护的 paths 变量并通过 placeholder_vars={'paths': ...} 传给 resolve_tool_command。
- **Target Files**: src/adk_dev_flow/workflow.py
- **Target Symbols**: build_dev_workflow

### Task T2: 同步更新 README.md 中 ADK_LINT_CMD 文档说明
在 README.md 环境变量表中补充 ADK_LINT_CMD 支持 {paths} 占位符。
- **Target Files**: README.md

## Locked Acceptance Test (`tests/test_issue_25_lint_paths_placeholder.py`)

```python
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
```

## TDD 基线红灯凭证 (Pre-flight Red Evidence)

- **基线执行退出码**: `1`
- **红灯有效性**: `纯净业务断言红灯`
- **错误摘要**: `adk_lint_cmd_paths_placeholder_existing_spaced_and_unicode_paths
FAILED tests/test_issue_25_lint_paths_placeholder.py::test_adk_lint_cmd_empty_targets_without_placeholder_and_failure_route
FAILED tests/test_issue_25_lint_paths_placeholder.py::test_readme_documents_adk_lint_cmd_paths_placeholder
3 failed in 2.26s

C:\workspace\adk-dev-flow\.venv\Lib\site-packages\pytest_asyncio\plugin.py:306: PytestDeprecationWarning: The configuration option "asyncio_default_fixture_loop_scope" is unset.
The event loop scope for asynchronous fixtures will default to the fixture scope. Future versions of pytest-asyncio will default the loop scope for asynchronous fixtures to "function" scope. Set the default fixture loop scope explicitly in order to avoid unexpected behavior in the future. Valid fixture loop scopes are: "function", "class", "module", "package", "session". Set it to "fixture-scope" to keep the current behavior.

  warnings.warn(PytestDeprecationWarning(_DEFAULT_FIXTURE_LOOP_SCOPE_UNSET))`

## 前置 Critic 审查报告 (Pre-Critic Review)

- **前置审查结论**: `APPROVED`
- **设计-测试契约一致性打分**: `0.9`
- **审查摘要**: 设计方案与需求一致：仅在 verify_python_node 为 ADK_LINT_CMD 注入 placeholder_vars={'paths':...}，并同步 README，白名单两文件（workflow.py、README.md）与 T1/T2 任务拆分合理，AST 影响面列出的其他文件均因 code_refs/调用传递命中，属于非目标改动。验收测试覆盖正例（存在/带空格/Unicode/缺失文件缩窄）、负例（空目标回退 '.'、无占位符原样透传）、异常（lint 非零退出路由 retry）与文档一致性四类场景，且以捕获完整 argv 与精确 placeholder 字典的方式设计，可有效防止返回常量或硬编码路径的投机实现，基线红灯为纯语义失败（3 failed，assertion），凭证可信。非阻塞建议：可考虑补充真实子进程而非全打桩的冒烟用例，以及降低对 wf.edges[1][0] 固定索引的耦合。
