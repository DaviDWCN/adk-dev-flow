"""Basic tests for adk-flow-sandbox."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

from adk_flow_sandbox import (
    SandboxManager,
    SandboxManagerProtocol,
    compute_file_sha256,
    is_protected_path,
)
from adk_flow_sandbox.worktree_utils import _validate_extra_dependency


def test_protected_path() -> None:
    assert is_protected_path(".adk/workflow.db") is True
    assert is_protected_path("src/app.py") is False


def test_extra_dependency_rejects_path_injection() -> None:
    ok, _ = _validate_extra_dependency("httpx>=0.27")
    assert ok is True
    bad, err = _validate_extra_dependency("../evil")
    assert bad is False
    assert err


def test_sha256_stable(tmp_path: Path) -> None:
    p = tmp_path / "t.py"
    p.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    assert compute_file_sha256(p) == compute_file_sha256(p)
    assert len(compute_file_sha256(p)) == 64


def _init_repo(tmp_path: Path) -> tuple[Path, str, str]:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    tests = tmp_path / "tests"
    tests.mkdir()
    (tmp_path / "src").mkdir()
    test_file = tests / "test_ok.py"
    test_file.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    digest = compute_file_sha256(test_file)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)
    locked = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()
    return test_file, digest, locked


def test_audit_rejects_out_of_allowlist(tmp_path: Path) -> None:
    _, digest, locked = _init_repo(tmp_path)
    (tmp_path / "secret.py").write_text("x = 1\n", encoding="utf-8")

    mgr = SandboxManager(tmp_path)
    assert isinstance(mgr, SandboxManagerProtocol)
    assert mgr.worktree.is_absolute()
    report = asyncio.run(
        mgr.audit_changes(
            allowed_paths=["src"],
            acceptance_test_path="tests/test_ok.py",
            locked_test_sha256=digest,
            locked_test_commit_sha=locked,
        )
    )
    assert report.ok is False
    assert any("secret.py" in v for v in report.violations)


def test_audit_allows_change_inside_allowlist(tmp_path: Path) -> None:
    _, digest, locked = _init_repo(tmp_path)
    (tmp_path / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    mgr = SandboxManager(tmp_path)
    report = asyncio.run(
        mgr.audit_changes(
            allowed_paths=["src"],
            acceptance_test_path="tests/test_ok.py",
            locked_test_sha256=digest,
            locked_test_commit_sha=locked,
        )
    )
    assert report.ok is True
    assert report.locked_test_tampered is False


def test_audit_restores_tampered_locked_test(tmp_path: Path) -> None:
    test_file, digest, locked = _init_repo(tmp_path)
    test_file.write_text("def test_ok():\n    assert False\n", encoding="utf-8")
    mgr = SandboxManager(tmp_path)
    report = asyncio.run(
        mgr.audit_changes(
            allowed_paths=["src"],
            acceptance_test_path="tests/test_ok.py",
            locked_test_sha256=digest,
            locked_test_commit_sha=locked,
        )
    )
    assert report.ok is False
    assert report.locked_test_tampered is True
    assert compute_file_sha256(test_file) == digest


def test_sync_dependencies_noop_when_empty(tmp_path: Path) -> None:
    mgr = SandboxManager(tmp_path)
    ok, msg = mgr.sync_dependencies([])
    assert ok is True
    assert msg == ""
