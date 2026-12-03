---
type: DevSpec
title: 'chore(ci): configure explicit ruff lint baseline and add Windows CI test matrix'
status: active
issue_iid: 23
target_branch: main
require_tdd_red: true
require_mutation_gate: false
spike: false
extra_dependencies: []
allowed_paths:
- ruff.toml
- .github/workflows/test.yml
acceptance_test_path: tests/test_issue_23_ci_and_ruff_config.py
tasks:
- id: T1
  title: 新增 ruff.toml 显式基线规则
  description: 创建 ruff.toml，设置 target-version='py311'、line-length=100 与 [lint] select=['E4','E7','E9','F821','F822','ASYNC221']。
  target_files:
  - ruff.toml
  target_symbols: []
- id: T2
  title: 更新 CI workflow 接入 ruff 与 Windows 测试矩阵
  description: 在 .github/workflows/test.yml 增加 ruff check 步骤及 windows-latest 核心测试
    job。
  target_files:
  - .github/workflows/test.yml
  target_symbols: []
doc_sync_note: 仅增加根目录 ruff.toml 与扩展 GitHub Actions CI workflow，不修改受保护文件 pyproject.toml、CLI、环境变量或项目文档。
---

# chore(ci): configure explicit ruff lint baseline and add Windows CI test matrix

## Summary
新增根目录 ruff.toml 显式配置高信噪比基线规则，并在 .github/workflows/test.yml 中增加 ruff check 门禁与 windows-latest 核心测试矩阵。

## Architecture Design

# Issue #23 架构设计方案：显式 Ruff 基线配置与 Windows CI 矩阵

## 1. 设计背景与路径边界
`pyproject.toml` 属于沙箱受保护路径（`PROTECTED_PATHS`），不可由 AI 工兵直接修改。Ruff 原生支持根目录 `ruff.toml` 并优先覆盖配置（且不触碰 `pyproject.toml` 受保护契约）。
因此本单通过新增根目录 `ruff.toml`（显式锁定 `[lint] select = ["E4", "E7", "E9", "F821", "F822", "ASYNC221"]`，`target-version = "py311"`，`line-length = 100`）与更新 `.github/workflows/test.yml` 完成 CI 门禁补齐。

## 2. 修改方案
1. **新增 `ruff.toml`**：显式配置 `target-version = "py311"`、`line-length = 100`、`[lint] select = ["E4", "E7", "E9", "F821", "F822", "ASYNC221"]`，消除不同机器全局 Ruff 配置差异导致的误报，保证在 `src` 与 `packages` 上零错误通过。
2. **更新 `.github/workflows/test.yml`**：
   - 在 `ubuntu-latest` 的 `pytest` job 中增加 `Lint (ruff)` step（执行 `.venv/bin/python -m ruff check src packages`）；
   - 新增 `windows-core` job（`runs-on: windows-latest`，`uv sync --frozen --extra dev`），执行 Windows 核心测试集（`tests/test_subproc.py`、`tests/test_crash_consistency_fault_injection.py`、`tests/test_flow_logging.py`、`tests/test_worktree_utils.py`、`tests/test_issue_24_worktree_packages_pypath.py`、`tests/test_issue_21_lint_and_async_kill.py`）。

## 3. 影响说明
不涉及任何 `.py` 运行时源码与外部文档契约变更，`doc_sync_note` 确认文档无需更新。

## Tasks Breakdown

### Task T1: 新增 ruff.toml 显式基线规则
创建 ruff.toml，设置 target-version='py311'、line-length=100 与 [lint] select=['E4','E7','E9','F821','F822','ASYNC221']。
- **Target Files**: ruff.toml

### Task T2: 更新 CI workflow 接入 ruff 与 Windows 测试矩阵
在 .github/workflows/test.yml 增加 ruff check 步骤及 windows-latest 核心测试 job。
- **Target Files**: .github/workflows/test.yml

## Locked Acceptance Test (`tests/test_issue_23_ci_and_ruff_config.py`)

```python
from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

import yaml


def test_ruff_toml_defines_explicit_lint_baseline_and_passes():
    root = Path(__file__).resolve().parents[1]
    ruff_cfg = root / "ruff.toml"
    assert ruff_cfg.is_file(), "ruff.toml must exist at repository root"

    parsed = tomllib.loads(ruff_cfg.read_text(encoding="utf-8"))
    assert parsed.get("target-version") == "py311"
    assert parsed.get("line-length") == 100
    select = parsed.get("lint", {}).get("select", [])
    for rule in ("E4", "E7", "E9", "F821", "F822", "ASYNC221"):
        assert rule in select, f"Missing baseline lint rule {rule!r} in ruff.toml"

    proc = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "--config", str(ruff_cfg), "src", "packages"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"ruff check failed:\n{proc.stdout}\n{proc.stderr}"


def test_ci_workflow_includes_ruff_lint_and_windows_matrix():
    root = Path(__file__).resolve().parents[1]
    wf_path = root / ".github" / "workflows" / "test.yml"
    assert wf_path.is_file()
    data = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
    jobs = data.get("jobs", {})
    assert isinstance(jobs, dict) and len(jobs) >= 2

    all_steps_text = []
    has_windows_job = False
    win_runs_core_tests = False
    for job in jobs.values():
        if not isinstance(job, dict):
            continue
        runs_on = str(job.get("runs-on") or "")
        steps = job.get("steps") or []
        step_runs = [str(s.get("run") or "") for s in steps if isinstance(s, dict)]
        all_steps_text.extend(step_runs)
        if "windows" in runs_on:
            has_windows_job = True
            joined = "\n".join(step_runs)
            if (
                "pytest" in joined
                and "test_subproc.py" in joined
                and "test_flow_logging.py" in joined
                and "test_worktree_utils.py" in joined
            ):
                win_runs_core_tests = True

    combined = "\n".join(all_steps_text)
    assert "ruff" in combined and "src" in combined and "packages" in combined, (
        "CI workflow must run ruff check on src and packages"
    )
    assert has_windows_job, "CI workflow must include a windows-latest job"
    assert win_runs_core_tests, "Windows CI job must execute core Windows safety/logging tests"
```

## TDD 基线红灯凭证 (Pre-flight Red Evidence)

- **基线执行退出码**: `1`
- **红灯有效性**: `纯净业务断言红灯`
- **错误摘要**: `ror
=========================== short test summary info ===========================
FAILED tests/test_issue_23_ci_and_ruff_config.py::test_ruff_toml_defines_explicit_lint_baseline_and_passes
FAILED tests/test_issue_23_ci_and_ruff_config.py::test_ci_workflow_includes_ruff_lint_and_windows_matrix
2 failed in 0.29s

C:\workspace\adk-dev-flow\.venv\Lib\site-packages\pytest_asyncio\plugin.py:306: PytestDeprecationWarning: The configuration option "asyncio_default_fixture_loop_scope" is unset.
The event loop scope for asynchronous fixtures will default to the fixture scope. Future versions of pytest-asyncio will default the loop scope for asynchronous fixtures to "function" scope. Set the default fixture loop scope explicitly in order to avoid unexpected behavior in the future. Valid fixture loop scopes are: "function", "class", "module", "package", "session". Set it to "fixture-scope" to keep the current behavior.

  warnings.warn(PytestDeprecationWarning(_DEFAULT_FIXTURE_LOOP_SCOPE_UNSET))`

## 前置 Critic 审查报告 (Pre-Critic Review)

- **前置审查结论**: `APPROVED`
- **设计-测试契约一致性打分**: `0.88`
- **审查摘要**: 设计与需求、影响面一致：目标为纯 CI/配置类改动，AST 影响面确认为 0 个生产文件和 0 个符号，白名单仅 ruff.toml 与 .github/workflows/test.yml，与设计的两步 T1/T2 拆分吻合，路径最小且不越界 PROTECTED_PATHS；基线红灯凭证为纯语义失败（2 failed 0.29s，两项断言均因文件缺失），有效性真实。验收测试具备基本防投机能力（结构化解析 + 真实执行 ruff），但 Windows 核心测试集校验偏弱、runs-on 仅做子串匹配、ruff 步骤未校验具体命令与位置，属可接受的非阻断性覆盖缺口，不影响核心契约的可验证性。建议后续（非阻断）增强：win_runs_core_tests 补齐全部六个测试文件、runs-on 精确匹配 windows-latest、ruff 步骤断言含 'ruff check' 与 'src packages'。
