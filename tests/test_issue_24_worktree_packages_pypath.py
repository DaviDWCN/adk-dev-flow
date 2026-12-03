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
