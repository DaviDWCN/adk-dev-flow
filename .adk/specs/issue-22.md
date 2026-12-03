---
type: DevSpec
title: 'fix(pipeline): flatten flow_analyze_impact top-level fields and skip no-op
  spec commit'
status: active
issue_iid: 22
target_branch: main
require_tdd_red: true
require_mutation_gate: false
spike: false
extra_dependencies: []
allowed_paths:
- src/adk_dev_flow/mcp_server.py
- src/adk_dev_flow/workflow.py
acceptance_test_path: tests/test_issue_22_impact_and_spec_commit.py
tasks:
- id: T1
  title: 透出 flow_analyze_impact 顶层影响面字段
  description: 在 src/adk_dev_flow/mcp_server.py::FlowService.flow_analyze_impact 当
    include_skeletons=True 时将 impact 字典字段 setdefault 到顶层。
  target_files:
  - src/adk_dev_flow/mcp_server.py
  target_symbols:
  - FlowService.flow_analyze_impact
- id: T2
  title: 跳过 save_and_commit_spec_in_worktree 空提交
  description: 在 src/adk_dev_flow/workflow.py::save_and_commit_spec_in_worktree 提交前校验
    git diff --cached --quiet，无新变更直接返回。
  target_files:
  - src/adk_dev_flow/workflow.py
  target_symbols:
  - save_and_commit_spec_in_worktree
doc_sync_note: 仅补全 flow_analyze_impact 顶层镜像字段与消除重复空 git commit，不改变 CLI、环境变量或既有架构文档契约。
---

# fix(pipeline): flatten flow_analyze_impact top-level fields and skip no-op spec commit

## Summary
让 flow_analyze_impact(include_skeletons=True) 在保留 impact 嵌套字典的同时将关键影响面字段镜像至顶层，并让 save_and_commit_spec_in_worktree 在无暂存变更时跳过空 commit。

## Architecture Design

# Issue #22 架构设计方案：拉平 `flow_analyze_impact` 顶层字段与消除空 Spec 提交

## 1. 根因
1. `src/adk_dev_flow/mcp_server.py::FlowService.flow_analyze_impact` 在 `include_skeletons=True` 时直接返回 `cg.get_test_generation_context(...)`，将 `ImpactReport` 嵌套在 `result["impact"]` 下，导致顶层缺失 `impacted_docs`、`suggested_allowed_paths`、`focused_allowed_paths` 等字段（与 `include_skeletons=False` 不一致）。
2. `src/adk_dev_flow/workflow.py::save_and_commit_spec_in_worktree` 在 `git add -f` 后无条件调用 `git commit`。当 `publish_mr_node` 再次调用它而 Spec 文件内容未变化时，`git commit` 返回 `returncode=1`，在结构化日志中产生伪报错。

## 2. 影响面与文档说明
修改仅限于 `mcp_server.py`（向 `include_skeletons=True` 的返回字典顶层通过 `setdefault` 镜像 `impact` 字段，同时保留原 `impact` 与骨架键，100% 向后兼容）及 `workflow.py` 内部 helper `save_and_commit_spec_in_worktree`（不改变签名与返回值语义），因此无需修改任何其他源码或架构文档。

## 3. 具体方案
1. `FlowService.flow_analyze_impact`：当 `include_skeletons=True` 时，若 `isinstance(result.get("impact"), dict)`，则遍历 `result["impact"].items()` 执行 `result.setdefault(k, v)`，保证顶层统一暴露 `impacted_docs`、`suggested_allowed_paths`、`focused_allowed_paths`、`impacted_production_files`、`impacted_test_files` 等字段。
2. `save_and_commit_spec_in_worktree`：在 `add_res.returncode == 0` 后，先执行 `await _git(["diff", "--cached", "--quiet", "--", rel_path], worktree)`；若 `returncode == 0`（无已暂存变更），直接 `return True, spec_file`；仅当存在实际变更时才执行 `git commit`。

## Tasks Breakdown

### Task T1: 透出 flow_analyze_impact 顶层影响面字段
在 src/adk_dev_flow/mcp_server.py::FlowService.flow_analyze_impact 当 include_skeletons=True 时将 impact 字典字段 setdefault 到顶层。
- **Target Files**: src/adk_dev_flow/mcp_server.py
- **Target Symbols**: FlowService.flow_analyze_impact

### Task T2: 跳过 save_and_commit_spec_in_worktree 空提交
在 src/adk_dev_flow/workflow.py::save_and_commit_spec_in_worktree 提交前校验 git diff --cached --quiet，无新变更直接返回。
- **Target Files**: src/adk_dev_flow/workflow.py
- **Target Symbols**: save_and_commit_spec_in_worktree

## Locked Acceptance Test (`tests/test_issue_22_impact_and_spec_commit.py`)

```python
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
```

## TDD 基线红灯凭证 (Pre-flight Red Evidence)

- **基线执行退出码**: `1`
- **红灯有效性**: `纯净业务断言红灯`
- **错误摘要**: `=============== short test summary info ===========================
FAILED tests/test_issue_22_impact_and_spec_commit.py::test_flow_analyze_impact_flattens_top_level_keys_with_skeletons
FAILED tests/test_issue_22_impact_and_spec_commit.py::test_save_and_commit_spec_in_worktree_skips_noop_commit
2 failed in 3.50s

C:\workspace\adk-dev-flow\.venv\Lib\site-packages\pytest_asyncio\plugin.py:306: PytestDeprecationWarning: The configuration option "asyncio_default_fixture_loop_scope" is unset.
The event loop scope for asynchronous fixtures will default to the fixture scope. Future versions of pytest-asyncio will default the loop scope for asynchronous fixtures to "function" scope. Set the default fixture loop scope explicitly in order to avoid unexpected behavior in the future. Valid fixture loop scopes are: "function", "class", "module", "package", "session". Set it to "fixture-scope" to keep the current behavior.

  warnings.warn(PytestDeprecationWarning(_DEFAULT_FIXTURE_LOOP_SCOPE_UNSET))`

## 前置 Critic 审查报告 (Pre-Critic Review)

- **前置审查结论**: `APPROVED`
- **设计-测试契约一致性打分**: `0.92`
- **审查摘要**: 设计与需求、AST 影响面一致：改动精确落在白名单内两个文件的两个符号（flow_analyze_impact、save_and_commit_spec_in_worktree），签名与返回值语义均不变，符合 100% 向后兼容声明。两条锁定验收测试在隔离 worktree 下呈现纯语义红灯（断言级失败，非导入/环境错误），且分别用『与 include_skeletons=False 结果逐字段等值』『spy 捕获 commit 调用 + rev-list 计数』做双重交叉验证，并补充正例（首次/变更后仍提交），可有效抵御返回常量或无条件跳过提交的投机实现。异常与边界方面覆盖了真实 git 仓库初始化、相同 spec 重复保存、spec 内容变更三种场景；仅 git diff --quiet 的非标准返回码分支与 rel_path 缺失等极端情况未显式测试，属可接受的次要缺口。任务拆分 T1/T2 与两条测试一一对应、粒度合理。判定可放行进入 Lock 阶段。
