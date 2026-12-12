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

    def test_cas_miss_does_not_apply_the_snapshot_status(self) -> None:
        self.store.create_run("moved")
        self.store.update_run("moved", status="VERIFYING")
        real = self.store.transition_run

        def move_then_miss(*_args: object, **_kwargs: object) -> bool:
            self.store.transition_run = real  # type: ignore[method-assign]
            real(
                "moved",
                expected_statuses=("VERIFYING",),
                new_status="REPAIRING",
                enforce_matrix=True,
            )
            return False

        self.store.transition_run = move_then_miss  # type: ignore[method-assign]
        _transition_or_update(
            self.store,
            "moved",
            expected_statuses=("VERIFYING",),
            new_status="ESCALATED",
            last_error_log="stale snapshot",
        )
        run = self.store.get_run("moved")
        self.assertEqual(run["status"], "REPAIRING")
        self.assertEqual(run["last_error_log"], "stale snapshot")

    def test_unrelated_status_cannot_skip_the_matrix(self) -> None:
        self.store.create_run("node")
        _transition_or_update(
            self.store,
            "node",
            expected_statuses=("REVIEWING",),
            new_status="MR_READY",
            mr_url="http://mr",
        )
        run = self.store.get_run("node")
        self.assertEqual(run["status"], "SPEC_DRAFTING")
        self.assertEqual(run["mr_url"], "http://mr")

    def test_fallback_follows_a_legal_edge(self) -> None:
        self.store.create_run("edge")
        self.store.update_run("edge", status="VERIFYING")
        _transition_or_update(
            self.store,
            "edge",
            expected_statuses=("REVIEWING",),
            new_status="REVIEWING",
            last_error_log="entered review",
        )
        run = self.store.get_run("edge")
        self.assertEqual(run["status"], "REVIEWING")
        self.assertEqual(run["last_error_log"], "entered review")


class TestFlowGitIdentity(unittest.IsolatedAsyncioTestCase):
    def _hidden_identity_env(self, empty: Path) -> dict[str, str]:
        env = os.environ.copy()
        for key in (
            "GIT_AUTHOR_NAME",
            "GIT_AUTHOR_EMAIL",
            "GIT_COMMITTER_NAME",
            "GIT_COMMITTER_EMAIL",
            "EMAIL",
        ):
            env.pop(key, None)
        env["GIT_CONFIG_GLOBAL"] = str(empty)
        env["GIT_CONFIG_SYSTEM"] = str(empty)
        return env

    def _author(self, repo: Path) -> str:
        log = subprocess.run(
            ["git", "-C", str(repo), "log", "-1", "--format=%an <%ae>"],
            check=True,
            capture_output=True,
            text=True,
        )
        return log.stdout.strip()

    async def test_commit_uses_fallback_only_when_identity_is_missing(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
        (repo / "a.txt").write_text("x\n", encoding="utf-8")
        subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True)
        empty = repo / "empty-gitconfig"
        empty.write_text("", encoding="utf-8")
        with patch.dict(os.environ, self._hidden_identity_env(empty), clear=True):
            res = await _git(["commit", "-m", "lock acceptance test"], repo)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self._author(repo), "ADK Dev Flow <adk-dev-flow@localhost>")

    async def test_commit_keeps_a_configured_identity(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
        (repo / "a.txt").write_text("x\n", encoding="utf-8")
        subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "Local Dev"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "local@dev.example"], cwd=repo, check=True)
        empty = repo / "empty-gitconfig"
        empty.write_text("", encoding="utf-8")
        with patch.dict(os.environ, self._hidden_identity_env(empty), clear=True):
            res = await _git(["commit", "-m", "keep local"], repo)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self._author(repo), "Local Dev <local@dev.example>")
