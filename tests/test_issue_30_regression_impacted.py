"""Issue #30: {impacted_tests} placeholder for ADK_REGRESSION_CMD.

任一受影响回归失败 → failure_sections → retry/escalate（既有路由，无需新逻辑）；
本文件覆盖载荷提取、过滤、引号、上限与占位符展开。
"""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest import mock

from adk_dev_flow.workflow import (
    _regression_max_files,
    build_impacted_tests_arg,
)
from adk_flow_sandbox.worktree_utils import resolve_tool_command


class ImpactedTestsBase(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmp_ctx = tempfile.TemporaryDirectory()
        self.worktree = Path(self._tmp_ctx.name)
        for rel in (
            "tests/test_a.py",
            "tests/test_b.py",
            "tests/space test.py",
            "tests/test_acc.py",
        ):
            path = self.worktree / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("def test_x():\n    pass\n", encoding="utf-8")
        self.addCleanup(self._tmp_ctx.cleanup)

    def tearDown(self) -> None:
        for key in ("ADK_REGRESSION_MAX_FILES",):
            os.environ.pop(key, None)


class TestExtractImpactedTests(ImpactedTestsBase):
    def test_nested_impact_payload(self) -> None:
        payload = {"impact": {"impacted_test_files": ["tests/test_a.py", "tests/test_b.py"]}}
        arg = build_impacted_tests_arg(self.worktree, payload, "tests/test_acc.py")
        self.assertEqual(arg, "tests/test_a.py tests/test_b.py")

    def test_flat_payload(self) -> None:
        payload = {"impacted_test_files": ["tests/test_a.py"]}
        self.assertEqual(
            build_impacted_tests_arg(self.worktree, payload, "tests/test_acc.py"),
            "tests/test_a.py",
        )

    def test_acceptance_test_and_missing_files_filtered(self) -> None:
        payload = {
            "impacted_test_files": [
                "tests/test_acc.py",  # 已由验收门禁运行
                "tests/missing.py",  # worktree 中不存在
                "tests/test_a.py",
            ]
        }
        self.assertEqual(
            build_impacted_tests_arg(self.worktree, payload, "tests/test_acc.py"),
            "tests/test_a.py",
        )

    def test_spaces_quoted_and_cap_applied(self) -> None:
        payload = {
            "impacted_test_files": [
                "tests/space test.py",
                "tests/test_a.py",
                "tests/test_b.py",
            ]
        }
        arg = build_impacted_tests_arg(
            self.worktree, payload, "tests/test_acc.py", max_files=2
        )
        self.assertEqual(arg, '"tests/space test.py" tests/test_a.py')

    def test_cap_zero_means_unlimited(self) -> None:
        payload = {"impacted_test_files": ["tests/test_a.py", "tests/test_b.py"]}
        arg = build_impacted_tests_arg(self.worktree, payload, "tests/test_acc.py", max_files=0)
        self.assertEqual(arg, "tests/test_a.py tests/test_b.py")

    def test_empty_or_invalid_payload_returns_empty(self) -> None:
        self.assertEqual(build_impacted_tests_arg(self.worktree, None, "tests/test_acc.py"), "")
        self.assertEqual(build_impacted_tests_arg(self.worktree, {}, "tests/test_acc.py"), "")
        self.assertEqual(
            build_impacted_tests_arg(self.worktree, {"impact": "oops"}, "tests/test_acc.py"), ""
        )


class TestRegressionMaxFilesEnv(ImpactedTestsBase):
    def test_default_is_20(self) -> None:
        self.assertEqual(_regression_max_files(), 20)

    def test_zero_disables_cap(self) -> None:
        os.environ["ADK_REGRESSION_MAX_FILES"] = "0"
        self.assertEqual(_regression_max_files(), 0)

    def test_garbage_falls_back_to_default(self) -> None:
        os.environ["ADK_REGRESSION_MAX_FILES"] = "oops"
        self.assertEqual(_regression_max_files(), 20)


class TestPlaceholderExpansion(ImpactedTestsBase):
    def test_resolve_tool_command_expands_impacted_tests(self) -> None:
        cmd = resolve_tool_command(
            "pytest",
            [],
            worktree=self.worktree,
            repo_root=self.worktree,
            env_override="python -m pytest -q {impacted_tests}",
            placeholder_vars={
                "impacted_tests": 'tests/test_a.py "tests/space test.py"',
                "test_path": "tests/test_acc.py",
            },
        )
        self.assertEqual(
            cmd,
            ["python", "-m", "pytest", "-q", "tests/test_a.py", "tests/space test.py"],
        )

    def test_command_without_placeholder_untouched(self) -> None:
        cmd = resolve_tool_command(
            "pytest",
            ["-q"],
            worktree=self.worktree,
            repo_root=self.worktree,
            env_override="python -m pytest -q {test_path}",
            placeholder_vars={"test_path": "tests/test_acc.py"},
        )
        self.assertEqual(cmd, ["python", "-m", "pytest", "-q", "tests/test_acc.py"])

    def test_end_to_end_arg_building_and_expansion(self) -> None:
        payload = {"impact": {"impacted_test_files": ["tests/test_a.py", "tests/test_b.py"]}}
        arg = build_impacted_tests_arg(self.worktree, payload, "tests/test_acc.py")
        cmd = resolve_tool_command(
            "pytest",
            [],
            worktree=self.worktree,
            repo_root=self.worktree,
            env_override="python -m pytest -q {impacted_tests}",
            placeholder_vars={"impacted_tests": arg},
        )
        self.assertEqual(
            cmd,
            ["python", "-m", "pytest", "-q", "tests/test_a.py", "tests/test_b.py"],
        )


if __name__ == "__main__":
    unittest.main()
