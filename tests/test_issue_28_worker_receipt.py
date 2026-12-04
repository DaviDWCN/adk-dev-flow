"""Issue #28: worker JSON receipt rate — files_changed alias and trailing-JSON extraction."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess  # noqa: F401  (kept for readers; stub uses CommandResult)
from unittest import mock

from adk_dev_flow import codebuddy_bridge, flow_logging
from adk_dev_flow.subproc import CommandResult


def _read_events(tmp: Path, run_id: str) -> list[dict]:
    path = tmp / ".adk" / "logs" / "runs" / run_id / "events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class WorkerReceiptBase(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp_ctx = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp_ctx.name)
        flow_logging.reset_logging_state()
        flow_logging.setup_logging(self.tmp)
        # LIFO: reset closes sinks before the temp dir is removed
        self.addCleanup(self._tmp_ctx.cleanup)
        self.addCleanup(flow_logging.reset_logging_state)

    async def _run_worker(self, stdout: str) -> dict:
        async def fake_run(cmd, **kwargs):
            return CommandResult(returncode=0, stdout=stdout, stderr="", timed_out=False)

        with mock.patch.object(codebuddy_bridge, "run_subprocess_safe", side_effect=fake_run):
            with flow_logging.bind_run(repo_root=str(self.tmp), run_id="receipt", attempt=0):
                return await codebuddy_bridge.run_codebuddy_worker(
                    worktree=self.tmp,
                    prompt="实现功能",
                    run_id="receipt",
                    allowed_paths=["src/"],
                    locked_tests=["tests/t.py"],
                    max_turns=5,
                )


class TestFilesChangedAlias(WorkerReceiptBase):
    async def test_files_changed_alias_normalized_and_counted(self) -> None:
        result = await self._run_worker(
            json.dumps({"files_changed": ["a.py"], "summary": "done"})
        )
        self.assertEqual(result["changed_files"], ["a.py"])
        rounds = [rec for rec in _read_events(self.tmp, "receipt") if rec["event"] == "worker.round"]
        self.assertEqual(rounds[0]["data"]["outcome"], "ok")
        self.assertEqual(rounds[0]["data"]["changed_files_count"], 1)

    async def test_changed_files_still_wins_when_present(self) -> None:
        result = await self._run_worker(
            json.dumps({"changed_files": ["keep.py"], "files_changed": ["ignore.py"], "summary": "s"})
        )
        self.assertEqual(result["changed_files"], ["keep.py"])
        self.assertNotIn("ignore.py", result["changed_files"])


class TestTrailingJsonExtraction(WorkerReceiptBase):
    async def test_prose_plus_trailing_json_fence_parses_as_ok(self) -> None:
        result = await self._run_worker(
            "我已完成实现，说明文字如下……\n\n```json\n"
            + json.dumps({"changed_files": ["b.py"], "summary": "修复完成"}, ensure_ascii=False)
            + "\n```"
        )
        self.assertEqual(result["changed_files"], ["b.py"])
        self.assertEqual(result["summary"], "修复完成")
        rounds = [rec for rec in _read_events(self.tmp, "receipt") if rec["event"] == "worker.round"]
        self.assertEqual(rounds[0]["data"]["outcome"], "ok")

    def test_extract_prefers_last_valid_dict_in_mixed_output(self) -> None:
        text = (
            "参考格式 {\"example\": true}，实际回执：\n"
            '{"changed_files": ["final.py"], "summary": "final"}'
        )
        extracted = codebuddy_bridge.extract_cli_text(text)
        self.assertEqual(json.loads(extracted)["changed_files"], ["final.py"])

    def test_single_dict_output_unchanged(self) -> None:
        text = '{"changed_files": ["x.py"], "summary": "s"}'
        self.assertEqual(json.loads(codebuddy_bridge.extract_cli_text(text))["changed_files"], ["x.py"])


if __name__ == "__main__":
    unittest.main()
