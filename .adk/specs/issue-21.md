---
type: DevSpec
title: 'fix(lint): resolve F821/F822 undefined symbols and ASYNC221 blocking taskkill'
status: active
issue_iid: 21
target_branch: main
require_tdd_red: true
require_mutation_gate: false
spike: false
extra_dependencies: []
allowed_paths:
- packages/adk-flow-graph/src/adk_flow_graph/ast_graph.py
- src/adk_dev_flow/workflow.py
- src/adk_dev_flow/flow_log_adapters.py
- packages/adk-flow-sandbox/src/adk_flow_sandbox/subproc.py
acceptance_test_path: tests/test_issue_21_lint_and_async_kill.py
tasks:
- id: T1
  title: 修复 ast_graph.py 缺失 Sequence 导入
  description: 在 packages/adk-flow-graph/src/adk_flow_graph/ast_graph.py 导入 collections.abc.Sequence。
  target_files:
  - packages/adk-flow-graph/src/adk_flow_graph/ast_graph.py
  target_symbols:
  - audit_ast_diff
- id: T2
  title: 修复 workflow.py 缺失 AtomicTask 导入与冗余变量
  description: 在 src/adk_dev_flow/workflow.py 导入 AtomicTask 并移除 build_dev_workflow
    中未使用的 deliver_mr_node。
  target_files:
  - src/adk_dev_flow/workflow.py
  target_symbols:
  - audit_symbol_alignment
  - build_dev_workflow
- id: T3
  title: 修复 flow_log_adapters.py __all__ 懒导出
  description: 在 src/adk_dev_flow/flow_log_adapters.py 增加 __getattr__ 以支持懒加载导出 FlowLogPlugin。
  target_files:
  - src/adk_dev_flow/flow_log_adapters.py
  target_symbols:
  - __getattr__
- id: T4
  title: 将 subproc._terminate_process_tree 的 taskkill 改为非阻塞
  description: 在 packages/adk-flow-sandbox/src/adk_flow_sandbox/subproc.py 提取同步辅助函数并在
    _terminate_process_tree 中通过 asyncio.to_thread 调用。
  target_files:
  - packages/adk-flow-sandbox/src/adk_flow_sandbox/subproc.py
  target_symbols:
  - _terminate_process_tree
doc_sync_note: 已核查 impacted_docs（README.md 与 docs/*.md）：FlowLogPlugin 已在 docs/observability.md
  既有记录中存在且与 __all__ 对齐，其余文档仅因文件级 code_refs 命中；本次不改公开签名、CLI 或配置，所有文档无需更新。
---

# fix(lint): resolve F821/F822 undefined symbols and ASYNC221 blocking taskkill

## Summary
修复 ast_graph.py 与 workflow.py 的 F821 未定义类型引用、workflow.py 的 F841 未使用变量、flow_log_adapters.py 的 F822 __all__ 导出缺失以及 subproc.py 的 ASYNC221 阻塞 taskkill 调用。

## Architecture Design

# Issue #21 架构设计方案：修复未定义符号、导出不一致与异步阻塞 taskkill

## 1. 缺陷清单
1. `packages/adk-flow-graph/src/adk_flow_graph/ast_graph.py:2416`：`audit_ast_diff` 使用 `Sequence[str]` 但未导入 `Sequence`（`F821`）。
2. `src/adk_dev_flow/workflow.py:1066`：`audit_symbol_alignment` 使用 `AtomicTask` 但未导入 `AtomicTask`（`F821`）；`workflow.py:2340` 存在未使用变量 `deliver_mr_node`（`F841`）。
3. `src/adk_dev_flow/flow_log_adapters.py:16`：`__all__` 已包含 `"FlowLogPlugin"` 且 `docs/observability.md` 已在 L40/46/76/79 描述 `FlowLogPlugin`，但模块级缺失 `__getattr__` 导致 `FlowLogPlugin` 无法从模块导出（`F822`）。
4. `packages/adk-flow-sandbox/src/adk_flow_sandbox/subproc.py:153`：`async def _terminate_process_tree` 在 `win32` 分支直接同步调用 `_sync_sp.run(["taskkill", ...])`（`ASYNC221`）。

## 2. 白名单收敛与文档核查结论
- **为什么白名单收敛为仅 4 个文件（而非 `suggested_allowed_paths` 中的 21 个下游文件和 43 个测试）**：`CodeGraph` 因文件级导入边将所有调用 `audit_ast_diff`、`build_dev_workflow`、`make_adk_runner`、`_terminate_process_tree` 的上下游文件列入 `suggested_allowed_paths`。但本次 4 项修复均严格保持现有公开函数签名不变；`FlowLogPlugin` 原本即列于 `__all__` 中，本次仅补齐其与 `__all__` 一致的懒加载解析（对现有调用方 `make_adk_runner` 完全透明），因此下游调用方无需修改。
- **为什么 17 项 `impacted_docs` 无需改动**：已逐一检索 `README.md` 与 `docs/*.md`：`FlowLogPlugin` 仅出现在 `docs/observability.md`（L40/46/76/79），且该文档原本就将其作为既定组件描述；其余 `README.md`、`docs/core-data-flow.md`、`docs/sandbox-flow.md` 等均因 `code_refs` 文件级引用被命中，内容不涉及本次内部类型注解、局部死变量或异步线程池调度细节，因此无需修改文档。

## 3. 修改方案
1. `ast_graph.py` 顶部导入 `from collections.abc import Sequence`（`audit_ast_diff` 签名不变）。
2. `workflow.py` 顶部导入 `AtomicTask`（补全 `audit_symbol_alignment` 注解），并移除 `build_dev_workflow` 中未使用的局部变量 `deliver_mr_node = publish_mr_node`（保留 `publish_mr_node` 边路由）。
3. `flow_log_adapters.py` 增加 `def __getattr__(name: str) -> Any:`，当 `name == "FlowLogPlugin"` 时返回 `_get_plugin_cls()`，否则抛出 `AttributeError`；保持模块顶层不导入 `google.adk` 的桩隔离约束。
4. `subproc.py` 提取同步辅助函数 `_run_taskkill_sync(pid: int)` 调用 `subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5.0, **no_window_kwargs())`，在 `_terminate_process_tree` 的 `win32` 分支中通过 `await asyncio.to_thread(_run_taskkill_sync, proc.pid)` 在工作线程非阻塞执行，保持 POSIX `killpg` 分支原样不变。

## Tasks Breakdown

### Task T1: 修复 ast_graph.py 缺失 Sequence 导入
在 packages/adk-flow-graph/src/adk_flow_graph/ast_graph.py 导入 collections.abc.Sequence。
- **Target Files**: packages/adk-flow-graph/src/adk_flow_graph/ast_graph.py
- **Target Symbols**: audit_ast_diff

### Task T2: 修复 workflow.py 缺失 AtomicTask 导入与冗余变量
在 src/adk_dev_flow/workflow.py 导入 AtomicTask 并移除 build_dev_workflow 中未使用的 deliver_mr_node。
- **Target Files**: src/adk_dev_flow/workflow.py
- **Target Symbols**: audit_symbol_alignment, build_dev_workflow

### Task T3: 修复 flow_log_adapters.py __all__ 懒导出
在 src/adk_dev_flow/flow_log_adapters.py 增加 __getattr__ 以支持懒加载导出 FlowLogPlugin。
- **Target Files**: src/adk_dev_flow/flow_log_adapters.py
- **Target Symbols**: __getattr__

### Task T4: 将 subproc._terminate_process_tree 的 taskkill 改为非阻塞
在 packages/adk-flow-sandbox/src/adk_flow_sandbox/subproc.py 提取同步辅助函数并在 _terminate_process_tree 中通过 asyncio.to_thread 调用。
- **Target Files**: packages/adk-flow-sandbox/src/adk_flow_sandbox/subproc.py
- **Target Symbols**: _terminate_process_tree

## Locked Acceptance Test (`tests/test_issue_21_lint_and_async_kill.py`)

```python
from __future__ import annotations

import ast
import inspect
import signal
import subprocess
import sys
import threading
import typing
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest


def test_get_type_hints_and_runtime_behavior_for_audit_functions():
    from adk_dev_flow.models import AtomicTask
    from adk_dev_flow.workflow import audit_symbol_alignment
    from adk_flow_graph.ast_graph import audit_ast_diff

    hints_diff = typing.get_type_hints(audit_ast_diff)
    assert "allowed_dangerous_calls" in hints_diff
    assert Sequence in typing.get_args(hints_diff["allowed_dangerous_calls"])

    hints_align = typing.get_type_hints(audit_symbol_alignment)
    assert hints_align["tasks"] == list[AtomicTask]

    tasks = [
        AtomicTask(
            id="T1",
            title="t",
            description="d",
            target_files=["src/a.py"],
            target_symbols=["present_fn"],
        )
    ]
    assert audit_symbol_alignment(tasks, {"src/a.py": ["present_fn"]}) == []
    missing = audit_symbol_alignment(tasks, {"src/a.py": ["other_fn"]})
    assert len(missing) == 1 and "present_fn" in missing[0]


def test_flow_log_adapters_lazy_export_preserves_stub_isolation():
    code = (
        "import sys\n"
        "import adk_dev_flow.flow_log_adapters as a\n"
        "assert 'google.adk.plugins' not in sys.modules\n"
        "assert 'FlowLogPlugin' in a.__all__\n"
        "assert 'FlowLogPlugin' not in vars(a)\n"
        "try:\n"
        "    getattr(a, 'NonExistentAdapterSymbol')\n"
        "except AttributeError:\n"
        "    pass\n"
        "else:\n"
        "    raise AssertionError('Expected AttributeError')\n"
        "assert 'google.adk.plugins' not in sys.modules\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, f"Stub isolation check failed:\n{proc.stdout}\n{proc.stderr}"

    from google.adk.plugins.base_plugin import BasePlugin
    import adk_dev_flow.flow_log_adapters as adapters

    cls = getattr(adapters, "FlowLogPlugin")
    assert inspect.isclass(cls)
    assert issubclass(cls, BasePlugin)
    assert cls is adapters._get_plugin_cls()


def test_ruff_f821_f822_async221_f841_clean_on_targets():
    root = Path(__file__).resolve().parents[1]
    targets = [
        str(root / "packages" / "adk-flow-graph" / "src" / "adk_flow_graph" / "ast_graph.py"),
        str(root / "src" / "adk_dev_flow" / "workflow.py"),
        str(root / "src" / "adk_dev_flow" / "flow_log_adapters.py"),
        str(root / "packages" / "adk-flow-sandbox" / "src" / "adk_flow_sandbox" / "subproc.py"),
    ]
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--isolated",
            "--select",
            "F821,F822,ASYNC221,F841",
            *targets,
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"ruff failed:\n{proc.stdout}\n{proc.stderr}"


def test_build_dev_workflow_removes_deliver_mr_node_and_preserves_routing(tmp_path: Path):
    from adk_dev_flow.forge_client import NullGitForge
    from adk_dev_flow.state_store import StateStore
    from adk_dev_flow.workflow import build_dev_workflow

    wf_path = Path(__file__).resolve().parents[1] / "src" / "adk_dev_flow" / "workflow.py"
    tree = ast.parse(wf_path.read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "build_dev_workflow")
    names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
    assert "deliver_mr_node" not in names

    wf = build_dev_workflow(tmp_path, StateStore(tmp_path), NullGitForge(), "dummy-run")
    assert len(wf.edges) == 2
    routing = wf.edges[1][1]
    assert isinstance(routing, dict)
    assert routing["passed"].__name__ == "publish_mr_node"
    assert routing["retry"].__name__ == "execute_worker_node"
    assert routing["escalated"].__name__ == "escalate_node"


@pytest.mark.asyncio
async def test_terminate_process_tree_offloads_taskkill_and_preserves_posix_branch():
    import adk_flow_sandbox.subproc as subproc_mod

    src_path = (
        Path(__file__).resolve().parents[1]
        / "packages"
        / "adk-flow-sandbox"
        / "src"
        / "adk_flow_sandbox"
        / "subproc.py"
    )
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    fn = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "_terminate_process_tree"
    )
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in ("run", "check_output", "call", "check_call"):
                pytest.fail(f"_terminate_process_tree must not call subprocess.{node.func.attr} directly")

    event_loop_thread_id = threading.get_ident()
    observed_threads: list[int] = []

    def fake_sp_run(*args, **kwargs):
        observed_threads.append(threading.get_ident())
        return SimpleNamespace(returncode=0)

    # Case 1: win32 with job_handle -> taskkill runs off event-loop thread + TerminateJobObject + CloseHandle + kill + wait
    fake_proc = SimpleNamespace(pid=99999, returncode=None)
    fake_proc.kill = mock.Mock()
    fake_proc.wait = mock.AsyncMock(return_value=0)

    with (
        mock.patch.object(subproc_mod.sys, "platform", "win32"),
        mock.patch.object(subproc_mod, "ctypes", create=True) as mock_ctypes,
        mock.patch("subprocess.run", side_effect=fake_sp_run) as mock_sp_run,
    ):
        mock_ctypes.windll.kernel32.TerminateJobObject = mock.Mock()
        mock_ctypes.windll.kernel32.CloseHandle = mock.Mock()
        res1 = await subproc_mod._terminate_process_tree(fake_proc, job_handle=4242)

    assert res1 is None
    mock_sp_run.assert_called_once()
    assert len(observed_threads) == 1
    assert observed_threads[0] != event_loop_thread_id
    call_args, call_kwargs = mock_sp_run.call_args
    assert call_args[0] == ["taskkill", "/F", "/T", "/PID", "99999"]
    assert call_kwargs.get("timeout") == 5.0
    mock_ctypes.windll.kernel32.TerminateJobObject.assert_called_once_with(4242, 1)
    mock_ctypes.windll.kernel32.CloseHandle.assert_called_once_with(4242)
    fake_proc.kill.assert_called_once()
    fake_proc.wait.assert_awaited_once()

    # Case 2: win32 taskkill OSError swallowed cleanly + job_handle=None -> still kills and awaits proc
    fake_proc2 = SimpleNamespace(pid=88888, returncode=None)
    fake_proc2.kill = mock.Mock()
    fake_proc2.wait = mock.AsyncMock(return_value=0)
    with (
        mock.patch.object(subproc_mod.sys, "platform", "win32"),
        mock.patch.object(subproc_mod, "ctypes", create=True) as mock_ctypes2,
        mock.patch("subprocess.run", side_effect=OSError("taskkill missing")),
    ):
        res2 = await subproc_mod._terminate_process_tree(fake_proc2, job_handle=None)
    assert res2 is None
    mock_ctypes2.windll.kernel32.TerminateJobObject.assert_not_called()
    fake_proc2.kill.assert_called_once()
    fake_proc2.wait.assert_awaited_once()

    # Case 3: POSIX branch -> uses os.killpg(pid, SIGKILL) and awaits proc without calling subprocess.run
    fake_proc3 = SimpleNamespace(pid=77777, returncode=None)
    fake_proc3.kill = mock.Mock()
    fake_proc3.wait = mock.AsyncMock(return_value=0)
    with (
        mock.patch.object(subproc_mod.sys, "platform", "linux"),
        mock.patch.object(subproc_mod.os, "killpg", create=True) as mock_killpg,
        mock.patch("subprocess.run") as mock_sp_posix,
    ):
        res3 = await subproc_mod._terminate_process_tree(fake_proc3, job_handle=None)
    assert res3 is None
    mock_sp_posix.assert_not_called()
    mock_killpg.assert_called_once_with(77777, signal.SIGKILL)
    fake_proc3.wait.assert_awaited_once()
```

## TDD 基线红灯凭证 (Pre-flight Red Evidence)

- **基线执行退出码**: `1`
- **红灯有效性**: `纯净业务断言红灯`
- **错误摘要**: `test_ruff_f821_f822_async221_f841_clean_on_targets
FAILED tests/test_issue_21_lint_and_async_kill.py::test_build_dev_workflow_removes_deliver_mr_node_and_preserves_routing
FAILED tests/test_issue_21_lint_and_async_kill.py::test_terminate_process_tree_offloads_taskkill_and_preserves_posix_branch
5 failed in 2.94s

C:\workspace\adk-dev-flow\.venv\Lib\site-packages\pytest_asyncio\plugin.py:306: PytestDeprecationWarning: The configuration option "asyncio_default_fixture_loop_scope" is unset.
The event loop scope for asynchronous fixtures will default to the fixture scope. Future versions of pytest-asyncio will default the loop scope for asynchronous fixtures to "function" scope. Set the default fixture loop scope explicitly in order to avoid unexpected behavior in the future. Valid fixture loop scopes are: "function", "class", "module", "package", "session". Set it to "fixture-scope" to keep the current behavior.

  warnings.warn(PytestDeprecationWarning(_DEFAULT_FIXTURE_LOOP_SCOPE_UNSET))`

## 前置 Critic 审查报告 (Pre-Critic Review)

- **前置审查结论**: `APPROVED`
- **设计-测试契约一致性打分**: `0.93`
- **审查摘要**: 验收测试与设计方案一致性良好：四项缺陷各有对应断言，且通过 typing.get_type_hints、运行时行为双验证、AST 静态扫描、线程标识、真实 edges 结构等手法抵御返回常量的投机实现。异常路径（taskkill OSError）与分支覆盖（win32/POSIX、job_handle 有无）充分，F822 同时校验惰性导出与 google.adk.plugins 桩隔离，白名单收敛至 4 个源文件合理（风险点：F841 仅对 deliver_mr_node 单点校验，未对多变量做兜底；ASYNC221 未覆盖 Popen 类间接调用——均非阻塞项）。可批准进入实施。
