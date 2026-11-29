---
type: DevSpec
title: 'fix(sandbox): isolate worktree extra_dependencies and validate PEP 508 specs'
status: active
issue_iid: null
target_branch: main
require_tdd_red: true
require_mutation_gate: true
spike: false
extra_dependencies: []
allowed_paths:
- src/adk_dev_flow/worktree_utils.py
acceptance_test_path: tests/test_worktree_dep_isolation.py
tasks:
- id: T1
  title: Add deterministic _validate_extra_dependency whitelist
  description: '在 src/adk_dev_flow/worktree_utils.py 新增 _validate_extra_dependency(spec:
    str) -> tuple[bool, str]，前置校验并拒绝参数/URL/路径/控制字符注入，禁止包名与 [extras] 内空格'
  target_files:
  - src/adk_dev_flow/worktree_utils.py
  target_symbols:
  - _validate_extra_dependency
- id: T2
  title: Isolate sync_worktree_dependencies_sync to worktree venv
  description: 重构 sync_worktree_dependencies_sync，禁止回退 repo_root/.venv，统一使用 worktree/.venv
    或 worktree/.adk/cache/venv，使用 '--' 传参并严格传播 venv 创建/安装失败与超时
  target_files:
  - src/adk_dev_flow/worktree_utils.py
  target_symbols:
  - sync_worktree_dependencies_sync
- id: T3
  title: Extend _find_venv_bin with .adk/cache/venv lookup
  description: 扩展 _find_venv_bin(base_dir, tool_name) 保持签名不变，按 .venv -> venv -> .adk/cache/venv
    顺序探测可执行文件，确保 resolve_tool_command 优先命中隔离沙箱
  target_files:
  - src/adk_dev_flow/worktree_utils.py
  target_symbols:
  - _find_venv_bin
  - resolve_tool_command
doc_sync_note: 仅内部加固 worktree 依赖校验与沙箱 venv 隔离，不破坏已有函数公共签名与文档核心流程契约。
---

# fix(sandbox): isolate worktree extra_dependencies and validate PEP 508 specs

## Summary
防止 extra_dependencies 参数/URL 注入并彻底禁止增量依赖安装回退污染主仓 .venv，全部隔离至 worktree 内部沙箱虚拟环境

## Architecture Design

1. T1 - 确定性 PEP 508 白名单校验（新增 `_validate_extra_dependency(spec: str) -> tuple[bool, str]`）：
   - 先做前置拒止检查：要求为 `str`，`strip()` 后非空；严禁任意控制字符/换行（`\r`/`\n`/`\t`/`\x00`）；严禁以 `-` 开头；严禁 URL/路径/命令注入特征（`://`、`git+`/`hg+`/`svn+`/`bzr+`/`file:`、`@`、`..`、`/`、`\`、`;`、`&`、`|`、`$`、反引号）。
   - 空白符规则明确无歧义：包名及 `[extras]` 内部严禁任何空白符（如 `foo[bad space]` 直接拒绝）；仅允许比较运算符与逗号周围存在单个可选 ASCII 空格（例如 `Requests[socks,security] >=2.0, <3`），然后用 strict regex `^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?(?:\[[A-Za-z0-9._,-]+\])?(?: *(?:===|==|!=|<=|>=|~=|<|>) *[A-Za-z0-9.*+_!-]+(?: *, *(?:===|==|!=|<=|>=|~=|<|>) *[A-Za-z0-9.*+_!-]+)*)?$` 精确校验。
   - 空列表 `[]` 直接返回 `(True, "")`；非空列表全量前置校验，任一项非法立刻返回 `(False, err)`，绝不创建 `.adk/cache/venv` 或触发任何子进程。

2. T2 - Worktree 隔离沙箱依赖安装（修改 `sync_worktree_dependencies_sync`）——**安装路径 100% 禁止回退到 `repo_root/.venv`**：
   - 安装目标选择：仅当 `worktree/.venv` 存在且 `_find_venv_bin(worktree, "python") is not None` 时使用 `worktree/.venv`；其余一切情况（包括 `worktree/.venv` 缺失或缺少可执行 `python` 的残缺目录）固定使用隔离沙箱 `worktree/.adk/cache/venv`。**严禁**以 `repo_root/.venv` 为目标，也**严禁**调用 `_find_venv_bin(repo_root, "python")`。
   - 创建隔离 venv（当 `_find_venv_bin(target_venv, "python") is None`）：有 `uv` 时固定执行 `[uv_bin, "venv", "--seed", str(target_venv)]`；无 `uv` 时固定执行 `[sys.executable, "-m", "venv", str(target_venv)]`。任何非零 `returncode` 或 `timed_out=True` 立即 fail-closed 返回 `(False, err)` 并中止安装。
   - 安装命令强制使用 `--` 分隔符传参：有 `uv` 时固定执行 `[uv_bin, "pip", "install", "--python", str(target_venv), "--", *validated_deps]`；无 `uv` 时使用目标 venv 内 `python` 执行 `[str(target_python), "-m", "pip", "install", "--", *validated_deps]`。任何非零 `returncode` 或 `timed_out=True` 均返回 `(False, err)`。

3. T3 - 只读工具查找优先级、临时产物过滤与白名单收敛说明（修改 `_find_venv_bin`，保持公共签名不变）：
   - `_find_venv_bin(base_dir: Path, tool_name: str)` 按 `.venv` -> `venv` -> `.adk/cache/venv` 依次探测可执行工具；若 `worktree/.venv` 为残缺空目录无目标工具，自动继续探测 `venv` 和 `.adk/cache/venv`。
   - 职责边界：`sync_worktree_dependencies_sync`（安装）绝不回退 `repo_root/.venv`；`resolve_tool_command`（只读探测）在 `worktree` 内按上述优先级命中，仅当 `worktree` 无任何可用环境时兼容既有契约回退 `repo_root/.venv`。`.adk/cache/` 已被 `_is_ephemeral_runtime_artifact` 屏蔽。
   - 关于 AST `suggested_allowed_paths` 与测试文件：`allowed_paths` 严格仅含 `src/adk_dev_flow/worktree_utils.py`，其余 AST 受影响生产/测试文件仅作只读影响面参考，严禁工兵修改；验收测试 `tests/test_worktree_dep_isolation.py` 由流水线在 `prepare_worktree_node` 自动写入并锁定 SHA-256。

## Tasks Breakdown

### Task T1: Add deterministic _validate_extra_dependency whitelist
在 src/adk_dev_flow/worktree_utils.py 新增 _validate_extra_dependency(spec: str) -> tuple[bool, str]，前置校验并拒绝参数/URL/路径/控制字符注入，禁止包名与 [extras] 内空格
- **Target Files**: src/adk_dev_flow/worktree_utils.py
- **Target Symbols**: _validate_extra_dependency

### Task T2: Isolate sync_worktree_dependencies_sync to worktree venv
重构 sync_worktree_dependencies_sync，禁止回退 repo_root/.venv，统一使用 worktree/.venv 或 worktree/.adk/cache/venv，使用 '--' 传参并严格传播 venv 创建/安装失败与超时
- **Target Files**: src/adk_dev_flow/worktree_utils.py
- **Target Symbols**: sync_worktree_dependencies_sync

### Task T3: Extend _find_venv_bin with .adk/cache/venv lookup
扩展 _find_venv_bin(base_dir, tool_name) 保持签名不变，按 .venv -> venv -> .adk/cache/venv 顺序探测可执行文件，确保 resolve_tool_command 优先命中隔离沙箱
- **Target Files**: src/adk_dev_flow/worktree_utils.py
- **Target Symbols**: _find_venv_bin, resolve_tool_command

## Locked Acceptance Test (`tests/test_worktree_dep_isolation.py`)

```python
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from adk_dev_flow.worktree_utils import (
    _find_venv_bin,
    _is_ephemeral_runtime_artifact,
    resolve_tool_command,
    sync_worktree_dependencies_sync,
)


class TestWorktreeDependencyIsolation(unittest.TestCase):
    def _make_fake_python(self, venv_dir: Path, tool_name: str = "python") -> Path:
        sub = "Scripts" if os.name == "nt" else "bin"
        exe = f"{tool_name}.exe" if os.name == "nt" else tool_name
        p = venv_dir / sub / exe
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("#!/bin/sh\n", encoding="utf-8")
        os.chmod(p, 0o755)
        return p

    def test_validate_extra_dependency_whitebox_whitelist_generalization(self) -> None:
        try:
            from adk_dev_flow.worktree_utils import _validate_extra_dependency
        except ImportError as exc:
            self.fail(f"Missing _validate_extra_dependency helper: {exc}")

        valid_samples = (
            "redis>=5.0.0",
            "httpx[http2]>=0.27",
            "Requests[socks,security] >=2.0,!=2.1,<3",
            "a~=1.4.5",
            "foo===1.0.post1",
            "my_pkg-2.core >=1.0, <2",
            "pydantic",
        )
        for dep in valid_samples:
            ok, err = _validate_extra_dependency(dep)
            self.assertTrue(ok, f"Valid PEP 508 spec {dep!r} rejected: {err}")
            self.assertEqual(err, "")

        invalid_samples = (
            "",
            "   ",
            "-v",
            "--",
            "--index-url=https://evil.example/simple",
            "-e .",
            "-r requirements.txt",
            "pkg@file:.",
            "pkg @ https://evil.example/pkg.whl",
            "git+https://evil.example/pkg.git",
            "foo===..",
            "foo===1..2",
            "foo[bad space]>=1.0",
            "requests; echo pwned",
            "pkg; python_version<'3'",
            "pkg\t; x",
            "pkg\x00",
            "pkg\n--pre",
            "../localpkg",
            "foo && id",
        )
        for bad in invalid_samples:
            ok, err = _validate_extra_dependency(bad)
            self.assertFalse(ok, f"Unsafe or malformed dep {bad!r} must be rejected")
            self.assertTrue(err, f"Rejected dep {bad!r} must include non-empty reason")

    def test_differential_valid_and_invalid_extra_dependencies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo_root = root / "repo"
            wt = root / "wt"
            repo_root.mkdir()
            wt.mkdir()

            with patch("adk_dev_flow.worktree_utils.run_subprocess_sync") as mock_empty:
                ok_empty, msg_empty = sync_worktree_dependencies_sync(wt, repo_root, [])
            self.assertTrue(ok_empty)
            self.assertEqual(msg_empty, "")
            self.assertEqual(mock_empty.call_count, 0)

            bad_cases = (
                ["--index-url=https://evil.example/simple"],
                ["-e", "."],
                ["-r requirements.txt"],
                ["git+https://evil.example/pkg.git"],
                ["pkg @ https://evil.example/pkg.whl"],
                ["foo===.."],
                ["requests; echo pwned"],
                ["foo && id"],
                ["../localpkg"],
                ["pkg\n--pre"],
                ["pkg\x00"],
                [""],
            )
            for bad in bad_cases:
                with patch("adk_dev_flow.worktree_utils.run_subprocess_sync") as mock_run:
                    ok, msg = sync_worktree_dependencies_sync(wt, repo_root, bad)
                self.assertFalse(ok, f"Must reject unsafe extra_deps={bad}")
                self.assertEqual(mock_run.call_count, 0, f"Must reject {bad} before spawning subprocess")
                self.assertTrue(msg)
                self.assertFalse(
                    (wt / ".adk" / "cache" / "venv").exists(),
                    f"Must not create venv directory for invalid extra_deps={bad}",
                )

            valid_deps = ["Requests[socks,security] >=2.0,<3", "packaging~=24.0"]
            recorded_cmds: list[list[str]] = []

            def fake_run(cmd, cwd=None, env=None, timeout_sec=120.0):
                recorded_cmds.append([str(c) for c in cmd])
                if len(cmd) >= 3 and cmd[1] == "venv":
                    self._make_fake_python(Path(cmd[-1]), "python")
                return SimpleNamespace(returncode=0, stdout="ok", stderr="", timed_out=False)

            with patch("adk_dev_flow.worktree_utils.shutil.which", return_value="uv"):
                with patch("adk_dev_flow.worktree_utils.run_subprocess_sync", side_effect=fake_run):
                    ok, _msg = sync_worktree_dependencies_sync(wt, repo_root, valid_deps)

            self.assertTrue(ok)
            self.assertEqual(len(recorded_cmds), 2, f"Expected venv create + install, got {recorded_cmds}")
            create_cmd, install_cmd = recorded_cmds
            isolated_venv = str((wt / ".adk" / "cache" / "venv").resolve())
            self.assertEqual(create_cmd[:3], ["uv", "venv", "--seed"])
            self.assertEqual(str(Path(create_cmd[-1]).resolve()), isolated_venv)
            self.assertEqual(install_cmd[:4], ["uv", "pip", "install", "--python"])
            self.assertEqual(str(Path(install_cmd[4]).resolve()), isolated_venv)
            self.assertIn("--", install_cmd)
            self.assertEqual(install_cmd[install_cmd.index("--") + 1 :], [d.strip() for d in valid_deps])

    def test_prefers_healthy_worktree_venv_and_never_targets_repo_root_venv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo_root = root / "repo"
            wt_with_venv = root / "wt_with_venv"
            wt_broken_venv = root / "wt_broken_venv"
            wt_cache_only = root / "wt_cache_only"
            self._make_fake_python(repo_root / ".venv", "python")
            self._make_fake_python(wt_with_venv / ".venv", "python")
            (wt_broken_venv / ".venv").mkdir(parents=True)
            wt_cache_only.mkdir(parents=True)

            cmds_branch1: list[list[str]] = []

            def fake_run_1(cmd, cwd=None, env=None, timeout_sec=120.0):
                cmds_branch1.append([str(c) for c in cmd])
                return SimpleNamespace(returncode=0, stdout="ok", stderr="", timed_out=False)

            with patch("adk_dev_flow.worktree_utils.shutil.which", return_value="uv"):
                with patch("adk_dev_flow.worktree_utils.run_subprocess_sync", side_effect=fake_run_1):
                    ok, _ = sync_worktree_dependencies_sync(wt_with_venv, repo_root, ["redis>=5.0.0"])
            self.assertTrue(ok)
            self.assertEqual(len(cmds_branch1), 1)
            self.assertFalse((wt_with_venv / ".adk" / "cache" / "venv").exists())
            self.assertEqual(str(Path(cmds_branch1[0][4]).resolve()), str((wt_with_venv / ".venv").resolve()))

            cmds_broken: list[list[str]] = []

            def fake_run_broken(cmd, cwd=None, env=None, timeout_sec=120.0):
                cmds_broken.append([str(c) for c in cmd])
                if len(cmd) >= 3 and cmd[1] == "venv":
                    self._make_fake_python(Path(cmd[-1]), "python")
                return SimpleNamespace(returncode=0, stdout="ok", stderr="", timed_out=False)

            with patch("adk_dev_flow.worktree_utils.shutil.which", return_value="uv"):
                with patch("adk_dev_flow.worktree_utils.run_subprocess_sync", side_effect=fake_run_broken):
                    ok_broken, _ = sync_worktree_dependencies_sync(wt_broken_venv, repo_root, ["redis>=5.0.0"])
            self.assertTrue(ok_broken)
            broken_cache_venv = str((wt_broken_venv / ".adk" / "cache" / "venv").resolve())
            self.assertEqual(str(Path(cmds_broken[-1][4]).resolve()), broken_cache_venv)

            cmds_branch3: list[list[str]] = []

            def fake_run_3(cmd, cwd=None, env=None, timeout_sec=120.0):
                cmds_branch3.append([str(c) for c in cmd])
                if len(cmd) >= 3 and cmd[1] == "venv":
                    self._make_fake_python(Path(cmd[-1]), "python")
                return SimpleNamespace(returncode=0, stdout="ok", stderr="", timed_out=False)

            with patch("adk_dev_flow.worktree_utils.shutil.which", return_value="uv"):
                with patch("adk_dev_flow.worktree_utils.run_subprocess_sync", side_effect=fake_run_3):
                    ok, _ = sync_worktree_dependencies_sync(wt_cache_only, repo_root, ["redis>=5.0.0"])
            self.assertTrue(ok)
            host_venv_str = str((repo_root / ".venv").resolve())
            for cmd in cmds_branch3:
                self.assertFalse(any(host_venv_str in tok for tok in cmd), f"Touched host venv: {cmd}")

    def test_fallback_to_stdlib_venv_and_failure_timeout_propagation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo_root = root / "repo"
            wt = root / "wt"
            self._make_fake_python(repo_root / ".venv", "python")
            wt.mkdir(parents=True)

            cmds_no_uv: list[list[str]] = []

            def fake_no_uv(cmd, cwd=None, env=None, timeout_sec=120.0):
                cmds_no_uv.append([str(c) for c in cmd])
                if "-m" in cmd and "venv" in cmd:
                    self._make_fake_python(Path(cmd[-1]), "python")
                return SimpleNamespace(returncode=0, stdout="ok", stderr="", timed_out=False)

            with patch("adk_dev_flow.worktree_utils.shutil.which", return_value=None):
                with patch("adk_dev_flow.worktree_utils.run_subprocess_sync", side_effect=fake_no_uv):
                    ok, _ = sync_worktree_dependencies_sync(wt, repo_root, ["redis>=5.0.0"])
            self.assertTrue(ok)
            self.assertEqual(len(cmds_no_uv), 2)
            create_cmd, pip_cmd = cmds_no_uv
            self.assertEqual(create_cmd[:3], [sys.executable, "-m", "venv"])
            isolated_venv = (wt / ".adk" / "cache" / "venv").resolve()
            self.assertEqual(Path(create_cmd[-1]).resolve(), isolated_venv)
            self.assertNotIn(str((repo_root / ".venv").resolve()), pip_cmd[0])
            self.assertIn(str(isolated_venv), str(Path(pip_cmd[0]).resolve()))
            self.assertIn("--", pip_cmd)
            self.assertEqual(pip_cmd[pip_cmd.index("--") + 1 :], ["redis>=5.0.0"])

            # Error 1: venv creation failure stops before install
            wt_venv_fail = root / "wt_venv_fail"
            wt_venv_fail.mkdir()
            calls_venv_fail: list[list[str]] = []

            def fake_fail_venv(cmd, cwd=None, env=None, timeout_sec=120.0):
                calls_venv_fail.append([str(c) for c in cmd])
                return SimpleNamespace(returncode=2, stdout="", stderr="venv create denied", timed_out=False)

            with patch("adk_dev_flow.worktree_utils.shutil.which", return_value="uv"):
                with patch("adk_dev_flow.worktree_utils.run_subprocess_sync", side_effect=fake_fail_venv):
                    ok_vf, msg_vf = sync_worktree_dependencies_sync(wt_venv_fail, repo_root, ["redis>=5.0.0"])
            self.assertFalse(ok_vf)
            self.assertEqual(len(calls_venv_fail), 1)
            self.assertIn("venv create denied", msg_vf)

            # Error 2: install non-zero exit (timed_out=False) must return (False, err)
            wt_inst_fail = root / "wt_inst_fail"
            wt_inst_fail.mkdir()

            def fake_fail_install(cmd, cwd=None, env=None, timeout_sec=120.0):
                if "venv" in cmd:
                    self._make_fake_python(Path(cmd[-1]), "python")
                    return SimpleNamespace(returncode=0, stdout="", stderr="", timed_out=False)
                return SimpleNamespace(returncode=1, stdout="", stderr="package not found", timed_out=False)

            with patch("adk_dev_flow.worktree_utils.shutil.which", return_value="uv"):
                with patch("adk_dev_flow.worktree_utils.run_subprocess_sync", side_effect=fake_fail_install):
                    ok_if, msg_if = sync_worktree_dependencies_sync(wt_inst_fail, repo_root, ["redis>=5.0.0"])
            self.assertFalse(ok_if)
            self.assertIn("package not found", msg_if)

            # Error 3: install timed_out=True fail-closed
            wt_timeout = root / "wt_timeout"
            wt_timeout.mkdir()

            def fake_timeout_install(cmd, cwd=None, env=None, timeout_sec=120.0):
                if "venv" in cmd:
                    self._make_fake_python(Path(cmd[-1]), "python")
                    return SimpleNamespace(returncode=0, stdout="", stderr="", timed_out=False)
                return SimpleNamespace(returncode=1, stdout="", stderr="install timed out", timed_out=True)

            with patch("adk_dev_flow.worktree_utils.shutil.which", return_value="uv"):
                with patch("adk_dev_flow.worktree_utils.run_subprocess_sync", side_effect=fake_timeout_install):
                    ok_to, msg_to = sync_worktree_dependencies_sync(wt_timeout, repo_root, ["redis>=5.0.0"])
            self.assertFalse(ok_to)
            self.assertTrue(msg_to)

    def test_find_venv_bin_precedence_and_ephemeral_cache_isolation(self) -> None:
        self.assertTrue(_is_ephemeral_runtime_artifact(".adk/cache/venv/bin/pytest"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo_root = root / "repo"
            wt = root / "wt"
            host_bin = self._make_fake_python(repo_root / ".venv", "pytest")
            (wt / ".venv").mkdir(parents=True)  # Incomplete .venv without pytest binary must skip cleanly
            cache_bin = self._make_fake_python(wt / ".adk" / "cache" / "venv", "pytest")

            # Cache venv in worktree skips broken .venv and takes precedence over repo_root/.venv
            cmd_cache = resolve_tool_command("pytest", ["-q"], worktree=wt, repo_root=repo_root)
            self.assertIsNotNone(cmd_cache)
            self.assertEqual(Path(cmd_cache[0]).resolve(), cache_bin.resolve())

            # worktree/venv takes precedence over worktree/.adk/cache/venv
            wt_std_venv_bin = self._make_fake_python(wt / "venv", "pytest")
            self.assertEqual(_find_venv_bin(wt, "pytest").resolve(), wt_std_venv_bin.resolve())
            self.assertEqual(
                Path(resolve_tool_command("pytest", ["-q"], worktree=wt, repo_root=repo_root)[0]).resolve(),
                wt_std_venv_bin.resolve(),
            )

            # worktree/.venv takes precedence over worktree/venv and worktree/.adk/cache/venv
            wt_dot_venv_bin = self._make_fake_python(wt / ".venv", "pytest")
            self.assertEqual(_find_venv_bin(wt, "pytest").resolve(), wt_dot_venv_bin.resolve())

            # Clean worktree (no worktree venv at all) allows read-only tool lookup fallback to repo_root/.venv
            empty_wt = root / "empty_wt"
            empty_wt.mkdir()
            cmd_host = resolve_tool_command("pytest", ["-q"], worktree=empty_wt, repo_root=repo_root)
            self.assertIsNotNone(cmd_host)
            self.assertEqual(Path(cmd_host[0]).resolve(), host_bin.resolve())
```

## TDD 基线红灯凭证 (Pre-flight Red Evidence)

- **基线执行退出码**: `1`
- **红灯有效性**: `纯净业务断言红灯`
- **错误摘要**: `nfigWarning: Unknown config option: asyncio_mode
  
    self._warn_or_fail_if_strict(f"Unknown config option: {key}\n")

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ===========================
FAILED tests/test_worktree_dep_isolation.py::TestWorktreeDependencyIsolation::test_differential_valid_and_invalid_extra_dependencies
FAILED tests/test_worktree_dep_isolation.py::TestWorktreeDependencyIsolation::test_fallback_to_stdlib_venv_and_failure_timeout_propagation
FAILED tests/test_worktree_dep_isolation.py::TestWorktreeDependencyIsolation::test_find_venv_bin_precedence_and_ephemeral_cache_isolation
FAILED tests/test_worktree_dep_isolation.py::TestWorktreeDependencyIsolation::test_prefers_healthy_worktree_venv_and_never_targets_repo_root_venv
FAILED tests/test_worktree_dep_isolation.py::TestWorktreeDependencyIsolation::test_validate_extra_dependency_whitebox_whitelist_generalization
5 failed, 1 warning in 0.45s`

## 前置 Critic 审查报告 (Pre-Critic Review)

- **前置审查结论**: `APPROVED`
- **设计-测试契约一致性打分**: `0.93`
- **审查摘要**: 设计与原始需求、T1/T2/T3 原子任务、白名单及测试锁定策略一致，无需修改任何生产/测试文件即可满足锁定验收测试。测试以白盒枚举+命令级断言+失败传播多维度构成反作弊闭环，能识别返回常量的投机实现并覆盖异常/边界(残缺 venv、超时、非零退出、控制字符、URL/路径注入)。无阻断性问题，建议批准进入 Lock 阶段。
