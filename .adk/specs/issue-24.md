---
type: DevSpec
title: 'fix(sandbox): include worktree packages/*/src in PYTHONPATH for monorepo isolation'
status: active
issue_iid: 24
target_branch: main
require_tdd_red: true
require_mutation_gate: false
spike: false
extra_dependencies: []
allowed_paths:
- packages/adk-flow-sandbox/src/adk_flow_sandbox/worktree_utils.py
- src/adk_dev_flow/codebuddy_bridge.py
acceptance_test_path: tests/test_issue_24_worktree_packages_pypath.py
tasks:
- id: T1
  title: 增强 build_worktree_subproc_env 扫描 packages/*/src
  description: 在 packages/adk-flow-sandbox/src/adk_flow_sandbox/worktree_utils.py
    的 build_worktree_subproc_env 中扫描 worktree/packages/*/src 并前置加入 PYTHONPATH。
  target_files:
  - packages/adk-flow-sandbox/src/adk_flow_sandbox/worktree_utils.py
  target_symbols:
  - build_worktree_subproc_env
- id: T2
  title: 在 run_codebuddy_worker 中复用隔离 PYTHONPATH 逻辑
  description: 更新 src/adk_dev_flow/codebuddy_bridge.py::run_codebuddy_worker 复用 build_worktree_subproc_env，确保
    worker 子进程同样优先导入 worktree/packages/*/src。
  target_files:
  - src/adk_dev_flow/codebuddy_bridge.py
  target_symbols:
  - run_codebuddy_worker
doc_sync_note: 仅修复运行期 PYTHONPATH 构建逻辑，不改变公开 API 或既有文档配置契约。
---

# fix(sandbox): include worktree packages/*/src in PYTHONPATH for monorepo isolation

## Summary
在 build_worktree_subproc_env 与 run_codebuddy_worker 中前置注入 worktree/packages/*/src 到 PYTHONPATH，修复 monorepo 子包在隔离 Worktree 中回退导入主仓旧源码的问题。

## Architecture Design

# Issue #24 架构设计方案：Monorepo Worktree `PYTHONPATH` 隔离增强

## 1. 根因
在 `uv` workspace monorepo 仓库（主包 `src/` + 子包 `packages/*/src`）中，editable 安装将 `adk_flow_*` 绑定到主仓的 `packages/*/src`。
目前 `build_worktree_subproc_env`（`packages/adk-flow-sandbox/src/adk_flow_sandbox/worktree_utils.py`）与 `run_codebuddy_worker`（`src/adk_dev_flow/codebuddy_bridge.py`）仅前置 `worktree/src` 和 `worktree`，导致 Worktree 内对 `packages/*/src` 的改动在运行 `pytest` / Worker 时仍回退导入主仓旧源码。

## 2. 修改方案
1. 在 `packages/adk-flow-sandbox/src/adk_flow_sandbox/worktree_utils.py::build_worktree_subproc_env` 中扫描 `wt / "packages"`（若存在目录）：按目录名排序收集所有存在 `src` 子目录的 `packages/<name>/src`，前置插入 `PYTHONPATH`（位于 `wt/src` 之后、`wt` / `.venv` / 原 `PYTHONPATH` 之前）。
2. 在 `src/adk_dev_flow/codebuddy_bridge.py::run_codebuddy_worker` 中复用 `build_worktree_subproc_env(worktree, env)`，保证工兵子进程与验收测试子进程使用完全一致的 `PYTHONPATH` 优先级顺序。
3. 保持所有现有函数签名不变；无 `packages/` 目录的普通仓库行为不变。

## Tasks Breakdown

### Task T1: 增强 build_worktree_subproc_env 扫描 packages/*/src
在 packages/adk-flow-sandbox/src/adk_flow_sandbox/worktree_utils.py 的 build_worktree_subproc_env 中扫描 worktree/packages/*/src 并前置加入 PYTHONPATH。
- **Target Files**: packages/adk-flow-sandbox/src/adk_flow_sandbox/worktree_utils.py
- **Target Symbols**: build_worktree_subproc_env

### Task T2: 在 run_codebuddy_worker 中复用隔离 PYTHONPATH 逻辑
更新 src/adk_dev_flow/codebuddy_bridge.py::run_codebuddy_worker 复用 build_worktree_subproc_env，确保 worker 子进程同样优先导入 worktree/packages/*/src。
- **Target Files**: src/adk_dev_flow/codebuddy_bridge.py
- **Target Symbols**: run_codebuddy_worker

## Locked Acceptance Test (`tests/test_issue_24_worktree_packages_pypath.py`)

```python
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest


def _load_worktree_utils_from_checkout():
    root = Path(__file__).resolve().parents[1]
    mod_path = root / "packages" / "adk-flow-sandbox" / "src" / "adk_flow_sandbox" / "worktree_utils.py"
    spec = importlib.util.spec_from_file_location("wt_utils_under_test", mod_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["wt_utils_under_test"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_build_worktree_subproc_env_prepends_monorepo_packages_src(tmp_path: Path):
    wu = _load_worktree_utils_from_checkout()
    wt = tmp_path / "wt"
    (wt / "src").mkdir(parents=True)
    (wt / "packages" / "pkg-b" / "src").mkdir(parents=True)
    (wt / "packages" / "pkg-a" / "src").mkdir(parents=True)
    (wt / "packages" / "no-src-dir").mkdir(parents=True)

    env = wu.build_worktree_subproc_env(wt, {"PYTHONPATH": "/legacy/site"})
    parts = env["PYTHONPATH"].split(os.pathsep)

    assert parts[0] == str((wt / "src").resolve())
    pkg_a = str((wt / "packages" / "pkg-a" / "src").resolve())
    pkg_b = str((wt / "packages" / "pkg-b" / "src").resolve())
    wt_root = str(wt.resolve())
    no_src = str((wt / "packages" / "no-src-dir").resolve())

    assert pkg_a in parts
    assert pkg_b in parts
    assert no_src not in parts
    assert parts.index(pkg_a) < parts.index(pkg_b) < parts.index("/legacy/site")
    assert parts.index(wt_root) < parts.index("/legacy/site")


def test_subprocess_imports_worktree_package_before_base_repo(tmp_path: Path):
    wu = _load_worktree_utils_from_checkout()
    base_pkg_src = tmp_path / "base_repo" / "packages" / "demo-pkg" / "src"
    (base_pkg_src / "demo_mod").mkdir(parents=True)
    (base_pkg_src / "demo_mod" / "__init__.py").write_text("SOURCE = 'base'\n", encoding="utf-8")

    wt = tmp_path / "wt"
    wt_pkg_src = wt / "packages" / "demo-pkg" / "src"
    (wt_pkg_src / "demo_mod").mkdir(parents=True)
    (wt_pkg_src / "demo_mod" / "__init__.py").write_text("SOURCE = 'worktree'\n", encoding="utf-8")

    env = wu.build_worktree_subproc_env(wt, {"PYTHONPATH": str(base_pkg_src)})
    out = subprocess.check_output(
        [sys.executable, "-c", "import demo_mod; print(demo_mod.SOURCE)"],
        env=env,
        text=True,
    ).strip()
    assert out == "worktree"


def test_non_monorepo_worktree_without_packages_unchanged(tmp_path: Path):
    wu = _load_worktree_utils_from_checkout()
    wt = tmp_path / "plain_wt"
    (wt / "src").mkdir(parents=True)
    env = wu.build_worktree_subproc_env(wt, {"PYTHONPATH": "/existing"})
    parts = env["PYTHONPATH"].split(os.pathsep)
    assert parts[:2] == [str((wt / "src").resolve()), str(wt.resolve())]
    assert parts[-1] == "/existing"


@pytest.mark.asyncio
async def test_run_codebuddy_worker_includes_monorepo_packages_src(tmp_path: Path):
    import adk_dev_flow.codebuddy_bridge as cb
    from adk_dev_flow.subproc import CommandResult

    wt = tmp_path / "wt"
    (wt / "src").mkdir(parents=True)
    (wt / "packages" / "adk-flow-core" / "src").mkdir(parents=True)

    captured_env: dict[str, str] = {}

    async def fake_run(cmd, *, cwd=None, env=None, timeout_sec=60.0, stdin_text=None):
        captured_env.update(env or {})
        return CommandResult(
            returncode=0,
            stdout='{"changed_files": [], "summary": "ok"}',
            stderr="",
            timed_out=False,
        )

    with mock.patch.object(cb, "run_subprocess_safe", side_effect=fake_run):
        await cb.run_codebuddy_worker(
            worktree=wt,
            prompt="hello",
            run_id="r1",
            allowed_paths=["src/x.py"],
            locked_tests=["tests/t.py"],
        )

    parts = captured_env["PYTHONPATH"].split(os.pathsep)
    assert str((wt / "packages" / "adk-flow-core" / "src").resolve()) in parts
```

## TDD 基线红灯凭证 (Pre-flight Red Evidence)

- **基线执行退出码**: `1`
- **红灯有效性**: `纯净业务断言红灯`
- **错误摘要**: `_build_worktree_subproc_env_prepends_monorepo_packages_src
FAILED tests/test_issue_24_worktree_packages_pypath.py::test_subprocess_imports_worktree_package_before_base_repo
FAILED tests/test_issue_24_worktree_packages_pypath.py::test_run_codebuddy_worker_includes_monorepo_packages_src
3 failed, 1 passed in 0.82s

C:\workspace\adk-dev-flow\.venv\Lib\site-packages\pytest_asyncio\plugin.py:306: PytestDeprecationWarning: The configuration option "asyncio_default_fixture_loop_scope" is unset.
The event loop scope for asynchronous fixtures will default to the fixture scope. Future versions of pytest-asyncio will default the loop scope for asynchronous fixtures to "function" scope. Set the default fixture loop scope explicitly in order to avoid unexpected behavior in the future. Valid fixture loop scopes are: "function", "class", "module", "package", "session". Set it to "fixture-scope" to keep the current behavior.

  warnings.warn(PytestDeprecationWarning(_DEFAULT_FIXTURE_LOOP_SCOPE_UNSET))`

## 前置 Critic 审查报告 (Pre-Critic Review)

- **前置审查结论**: `APPROVED`
- **设计-测试契约一致性打分**: `0.92`
- **审查摘要**: 契约完整，设计/需求/影响面/任务拆分一致，验收测试含真实子进程导入与排序断言，无法被返回常量投机实现欺骗通过；白名单严格收敛到两个目标文件，原子任务拆分合理。无阻断项，Approved。
