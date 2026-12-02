"""Basic tests for adk-flow-graph."""

from __future__ import annotations

from pathlib import Path

import pytest

from adk_flow_graph import (
    AstDiffReport,
    CodeGraph,
    CodeGraphProtocol,
    ImpactReport,
    audit_ast_diff,
)


def test_audit_ast_diff_detects_dangerous_call() -> None:
    report = audit_ast_diff("", "import os\nos.system('ls')\n", "t.py")
    assert isinstance(report, AstDiffReport)
    assert report.has_issues is True
    assert any("os.system" in d for d in report.dangerous_nodes)


def test_audit_ast_diff_clean() -> None:
    report = audit_ast_diff("", "def add(a: int, b: int) -> int:\n    return a + b\n", "t.py")
    assert report.has_issues is False
    assert report.syntax_ok is True


def test_audit_ast_diff_syntax_error() -> None:
    report = audit_ast_diff("", "def broken(\n", "t.py")
    assert report.syntax_ok is False
    assert report.has_issues is True


def test_codegraph_protocol(tmp_path: Path) -> None:
    (tmp_path / "hello.py").write_text("def greet() -> str:\n    return 'hi'\n")
    g = CodeGraph(tmp_path)
    assert isinstance(g, CodeGraphProtocol)
    report = g.analyze_impact(["hello.py"])
    assert isinstance(report, ImpactReport)
    assert "hello.py" in report.target_paths or any("hello.py" in p for p in report.target_paths)
    g.close()


def test_get_upstream_skeletons(tmp_path: Path) -> None:
    (tmp_path / "mod.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n"
    )
    g = CodeGraph(tmp_path)
    skeletons = g.get_upstream_skeletons(["mod.py"])
    assert isinstance(skeletons, dict)
    g.close()
