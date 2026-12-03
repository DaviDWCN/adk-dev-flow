"""Closed runs stay closed when a background writer arrives late."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from adk_dev_flow.state_store import StateStore
from adk_dev_flow.workflow import _escalate_run, _git, _transition_or_update


class TestStatusSingleWriter(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = StateStore(Path(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _abort(self, run_id: str) -> None:
        self.store.create_run(run_id)
        self.assertTrue(
            self.store.transition_run(
                run_id,
                expected_statuses=("SPEC_DRAFTING",),
                new_status="ABORTED",
                enforce_matrix=True,
            )
        )

    def test_transition_fallback_does_not_revive_aborted_run(self) -> None:
        self._abort("late")
        _transition_or_update(
            self.store,
            "late",
            expected_statuses=("VERIFYING",),
            new_status="ESCALATED",
            last_error_log="publish path lost the race",
        )
        run = self.store.get_run("late")
        self.assertEqual(run["status"], "ABORTED")
        self.assertEqual(run["last_error_log"], "publish path lost the race")

    def test_escalate_helper_does_not_revive_aborted_run(self) -> None:
        self._abort("boom")
        changed = _escalate_run(
            self.store,
            "boom",
            last_error_log="Workflow 异常: Cancelled",
        )
        self.assertFalse(changed)
        run = self.store.get_run("boom")
        self.assertEqual(run["status"], "ABORTED")
        self.assertIn("Workflow 异常", run["last_error_log"])

    def test_escalate_from_verifying_still_sticks(self) -> None:
        self.store.create_run("live")
        self.store.update_run("live", status="VERIFYING")
        changed = _escalate_run(self.store, "live", last_error_log="audit failed")
        self.assertTrue(changed)
        self.assertEqual(self.store.get_run("live")["status"], "ESCALATED")


class TestFlowGitIdentity(unittest.IsolatedAsyncioTestCase):
    async def test_commit_succeeds_without_configured_identity(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
        (repo / "a.txt").write_text("x\n", encoding="utf-8")
        subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True)
        empty = repo / "empty-gitconfig"
        empty.write_text("", encoding="utf-8")
        with patch.dict(
            os.environ,
            {"GIT_CONFIG_GLOBAL": str(empty), "GIT_CONFIG_SYSTEM": str(empty)},
            clear=False,
        ):
            res = await _git(["commit", "-m", "lock acceptance test"], repo)
        self.assertEqual(res.returncode, 0, res.stderr)
