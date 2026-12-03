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

            with patch("adk_flow_sandbox.worktree_utils.run_subprocess_sync") as mock_empty:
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
                with patch("adk_flow_sandbox.worktree_utils.run_subprocess_sync") as mock_run:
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

            with patch("adk_flow_sandbox.worktree_utils.shutil.which", return_value="uv"):
                with patch("adk_flow_sandbox.worktree_utils.run_subprocess_sync", side_effect=fake_run):
                    ok, _msg = sync_worktree_dependencies_sync(wt, repo_root, valid_deps)

            self.assertTrue(ok)
            self.assertEqual(len(recorded_cmds), 2, f"Expected venv create + install, got {recorded_cmds}")
            create_cmd, install_cmd = recorded_cmds
            isolated_venv = str((wt / ".adk" / "cache" / "venv").resolve())
            self.assertEqual(create_cmd[:4], ["uv", "venv", "--seed", "--python"])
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

            with patch("adk_flow_sandbox.worktree_utils.shutil.which", return_value="uv"):
                with patch("adk_flow_sandbox.worktree_utils.run_subprocess_sync", side_effect=fake_run_1):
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

            with patch("adk_flow_sandbox.worktree_utils.shutil.which", return_value="uv"):
                with patch("adk_flow_sandbox.worktree_utils.run_subprocess_sync", side_effect=fake_run_broken):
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

            with patch("adk_flow_sandbox.worktree_utils.shutil.which", return_value="uv"):
                with patch("adk_flow_sandbox.worktree_utils.run_subprocess_sync", side_effect=fake_run_3):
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

            with patch("adk_flow_sandbox.worktree_utils.shutil.which", return_value=None):
                with patch("adk_flow_sandbox.worktree_utils.run_subprocess_sync", side_effect=fake_no_uv):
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

            with patch("adk_flow_sandbox.worktree_utils.shutil.which", return_value="uv"):
                with patch("adk_flow_sandbox.worktree_utils.run_subprocess_sync", side_effect=fake_fail_venv):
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

            with patch("adk_flow_sandbox.worktree_utils.shutil.which", return_value="uv"):
                with patch("adk_flow_sandbox.worktree_utils.run_subprocess_sync", side_effect=fake_fail_install):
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

            with patch("adk_flow_sandbox.worktree_utils.shutil.which", return_value="uv"):
                with patch("adk_flow_sandbox.worktree_utils.run_subprocess_sync", side_effect=fake_timeout_install):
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

    def test_build_worktree_subproc_env_exposes_cache_venv_site_packages_to_pytest(self) -> None:
        from adk_dev_flow.worktree_utils import build_worktree_subproc_env

        with tempfile.TemporaryDirectory() as tmp:
            wt = Path(tmp) / "wt"
            (wt / "src").mkdir(parents=True)
            win_sp = wt / ".adk" / "cache" / "venv" / "Lib" / "site-packages"
            posix_sp = wt / ".adk" / "cache" / "venv" / "lib" / "python3.12" / "site-packages"
            win_sp.mkdir(parents=True)
            posix_sp.mkdir(parents=True)

            env = build_worktree_subproc_env(wt, base_env={"PYTHONPATH": "/existing/extra"})
            parts = env["PYTHONPATH"].split(";" if os.name == "nt" else ":")
            self.assertEqual(Path(parts[0]).resolve(), (wt / "src").resolve())
            self.assertEqual(Path(parts[1]).resolve(), wt.resolve())
            resolved_parts = [str(Path(p).resolve()) for p in parts[:-1]]
            self.assertIn(str(win_sp.resolve()), resolved_parts)
            self.assertIn(str(posix_sp.resolve()), resolved_parts)
            self.assertEqual(parts[-1], "/existing/extra")

    def test_run_tdd_red_preflight_injects_worktree_pythonpath(self) -> None:
        import asyncio
        from adk_dev_flow.models import AtomicTask, SpecContract
        from adk_dev_flow.workflow import run_tdd_red_preflight

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            wt = Path(tmp) / "wt"
            root.mkdir()
            cache_sp = wt / ".adk" / "cache" / "venv" / ("Lib" if os.name == "nt" else "lib/python3.12") / "site-packages"
            cache_sp.mkdir(parents=True)
            (wt / "src").mkdir(parents=True)
            captured_env: list[dict[str, str]] = []

            async def fake_safe(cmd, cwd=None, env=None, timeout_sec=120.0, stdin_text=None):
                captured_env.append(dict(env or {}))
                return SimpleNamespace(returncode=1, stdout="FAILED ... AssertionError", stderr="", timed_out=False)

            spec = SpecContract(
                title="T",
                summary="S",
                allowed_paths=["src/a.py"],
                acceptance_test_path="tests/test_a.py",
                acceptance_test_code="def test_a():\n    assert False\n",
                tasks=[AtomicTask(id="T1", title="T", description="D", target_files=["src/a.py"])],
            )
            with patch("adk_dev_flow.workflow.resolve_tool_command", return_value=["pytest", "-q"]):
                with patch("adk_dev_flow.workflow.run_subprocess_safe", side_effect=fake_safe):
                    asyncio.run(run_tdd_red_preflight(spec, wt, root))

            self.assertEqual(len(captured_env), 1)
            pypath = captured_env[0].get("PYTHONPATH", "")
            self.assertIn(str(cache_sp.resolve()), pypath)
            self.assertIn(str((wt / "src").resolve()), pypath)

    def test_verify_python_node_falls_back_to_preferred_python_when_pytest_not_on_path(self) -> None:
        import asyncio
        from adk_dev_flow.models import AtomicTask, SpecContract
        from adk_dev_flow.state_store import StateStore
        from adk_dev_flow.workflow import build_dev_workflow

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            (root / "src" / "mypkg").mkdir(parents=True)
            (root / "src" / "mypkg" / "__init__.py").write_text("x = 1\n", encoding="utf-8")
            import subprocess
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "T"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=root, check=True)
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)

            store = StateStore(root)
            run_id = "fallback-py-01"
            store.create_run(run_id)
            spec = SpecContract(
                title="Fallback pytest",
                summary="Use ADK_PYTHON when bare pytest unavailable",
                allowed_paths=["src/mypkg/"],
                acceptance_test_path="tests/test_a.py",
                acceptance_test_code="def test_a():\n    assert True\n",
                require_tdd_red=False,
                tasks=[AtomicTask(id="T1", title="T", description="D", target_files=["src/mypkg/__init__.py"])],
            )
            store.update_run(run_id, status="SPEC_LOCKED", spec_json=spec.model_dump_json())

            from unittest.mock import MagicMock
            fake_gl = MagicMock()
            fake_gl.enabled = False
            wf = build_dev_workflow(root, store, fake_gl, run_id=run_id)
            verify_node = None
            for edge in wf.edges:
                for item in edge:
                    items = item.values() if isinstance(item, dict) else (item if isinstance(item, (list, tuple)) else [item])
                    for cand in items:
                        if callable(cand) and cand.__name__ == "verify_python_node":
                            verify_node = cand
            self.assertIsNotNone(verify_node)

            (root / "src" / "mypkg" / "__init__.py").write_text("x = 2\n", encoding="utf-8")
            seen_cmds: list[list[str]] = []

            async def fake_safe(cmd, cwd=None, env=None, timeout_sec=120.0, stdin_text=None):
                seen_cmds.append([str(c) for c in cmd])
                return SimpleNamespace(returncode=0, stdout="1 passed", stderr="", timed_out=False)

            async def _audit_ok(*_args, **_kwargs):
                return SimpleNamespace(
                    ok=True,
                    violations=[],
                    touched_files=["src/mypkg/__init__.py"],
                )

            with patch.dict(os.environ, {"ADK_PYTHON": r"C:\custom\venv\python.exe", "ADK_LINT_CMD": "skip"}, clear=False):
                with patch(
                    "adk_dev_flow.workflow.resolve_tool_command",
                    side_effect=lambda tool, *a, **kw: None if tool == "ruff" else ["pytest", "-q", "tests/test_a.py"],
                ):
                    with patch("shutil.which", return_value=None):
                        with patch("adk_flow_sandbox.manager.audit_worktree_changes", _audit_ok):
                            with patch("adk_dev_flow.workflow.run_subprocess_safe", side_effect=fake_safe):
                                asyncio.run(verify_node({"spec": spec.model_dump(), "worktree": str(root), "attempt": 0, "locked_test_sha256": "abc", "locked_test_commit_sha": "HEAD", "worker_summary": "ok", "worker_changed_files": ["src/mypkg/__init__.py"]}))

            pytest_cmds = [c for c in seen_cmds if any("pytest" in tok for tok in c)]
            self.assertTrue(pytest_cmds, f"verify_python_node should execute pytest command, saw {seen_cmds}")
            self.assertEqual(pytest_cmds[0][:3], [r"C:\custom\venv\python.exe", "-m", "pytest"])
