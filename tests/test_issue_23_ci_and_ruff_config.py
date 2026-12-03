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
