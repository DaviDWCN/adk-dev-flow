"""Judges for the flow_logging core module (issue #13).

Four of these are mutation judges (see issue #19): purity / fail_open /
isolation / redact. Each must fail when its mutant is applied.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from adk_dev_flow import flow_logging


def _clear_log_env() -> None:
    for key in list(os.environ):
        if key.startswith("ADK_LOG_"):
            os.environ.pop(key, None)


class _StdoutGuard:
    def __init__(self) -> None:
        self.chars = 0

    def write(self, text: str) -> int:  # noqa: D102
        self.chars += len(text)
        return len(text)

    def flush(self) -> None:  # noqa: D102
        return None


class FlowLoggingBase(unittest.TestCase):
    def setUp(self) -> None:
        _clear_log_env()
        self.tmp = Path(self.enterContext(_make_tmpdir()))
        flow_logging.reset_logging_state()
        self.addCleanup(flow_logging.reset_logging_state)

    def events_file(self, run_id: str) -> Path:
        return self.tmp / ".adk" / "logs" / "runs" / run_id / "events.jsonl"

    def server_file(self) -> Path:
        return self.tmp / ".adk" / "logs" / "server.jsonl"

    def read_jsonl(self, path: Path) -> list[dict]:
        if not path.exists():
            return []
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.append(json.loads(line))
        return out


def _make_tmpdir():
    import tempfile

    return tempfile.TemporaryDirectory()


class TestEmitAndLayout(FlowLoggingBase):
    def test_emit_writes_jsonl_with_run_context(self) -> None:
        flow_logging.setup_logging(self.tmp)
        with flow_logging.bind_run(repo_root=str(self.tmp), run_id="runa", attempt=2, node="verify_python_node"):
            flow_logging.emit("test.evt", key="value", nested={"a": 1})
        records = self.read_jsonl(self.events_file("runa"))
        self.assertEqual(len(records), 1)
        rec = records[0]
        self.assertEqual(rec["event"], "test.evt")
        self.assertEqual(rec["run_id"], "runa")
        self.assertEqual(rec["attempt"], 2)
        self.assertEqual(rec["node"], "verify_python_node")
        self.assertEqual(rec["level"], "INFO")
        self.assertEqual(rec["data"]["key"], "value")
        self.assertEqual(rec["data"]["nested"], {"a": 1})
        self.assertTrue(rec["ts"].endswith("Z"))
        self.assertFalse(self.server_file().exists())

    def test_unbound_records_go_to_server_log(self) -> None:
        flow_logging.setup_logging(self.tmp)
        flow_logging.emit("server.evt", note="no ctx")
        records = self.read_jsonl(self.server_file())
        self.assertEqual(len(records), 1)
        self.assertIsNone(records[0]["run_id"])
        self.assertEqual(records[0]["logger"], "adk_flow.runtime")

    def test_nested_bind_restores_context(self) -> None:
        flow_logging.setup_logging(self.tmp)
        with flow_logging.bind_run(repo_root=str(self.tmp), run_id="outer"):
            with flow_logging.bind_run(node="n1", attempt=3):
                flow_logging.emit("deep.evt")
            flow_logging.emit("outer.evt")
        records = self.read_jsonl(self.events_file("outer"))
        self.assertEqual(records[0]["node"], "n1")
        self.assertEqual(records[0]["attempt"], 3)
        self.assertIsNone(records[1]["node"])
        self.assertIsNone(records[1]["attempt"])

    def test_emit_for_writes_into_run_file(self) -> None:
        flow_logging.setup_logging(self.tmp)
        flow_logging.emit_for("late", self.tmp, "run.cancelled", level=30, elapsed_sec=1.5)
        records = self.read_jsonl(self.events_file("late"))
        self.assertEqual(records[0]["event"], "run.cancelled")
        self.assertEqual(records[0]["data"]["elapsed_sec"], 1.5)

    def test_adk_namespace_records_are_captured(self) -> None:
        flow_logging.setup_logging(self.tmp)
        logging.getLogger("google_adk.workflow.test").warning("node boom")
        records = self.read_jsonl(self.server_file())
        self.assertEqual(records[0]["logger"], "google_adk.workflow.test")
        self.assertEqual(records[0]["level"], "WARNING")

    def test_level_off_is_silent(self) -> None:
        os.environ["ADK_LOG_LEVEL"] = "OFF"
        flow_logging.setup_logging(self.tmp)
        flow_logging.emit("off.evt", x=1)
        self.assertFalse((self.tmp / ".adk" / "logs").exists())


class TestStdoutPurity(FlowLoggingBase):
    """Judge K2: a print()-based sink must fail this test."""

    def test_no_stdout_bytes_at_debug_with_artifacts(self) -> None:
        flow_logging.setup_logging(self.tmp)
        guard = _StdoutGuard()
        with mock.patch("sys.stdout", guard):
            with flow_logging.bind_run(repo_root=str(self.tmp), run_id="pure"):
                flow_logging.emit("purity.evt", big="x" * 500)
                flow_logging.write_artifact("probe.txt", "y" * 300)
                logging.getLogger("google_adk.workflow").warning("adk noise")
        self.assertEqual(guard.chars, 0)


class TestFailOpen(FlowLoggingBase):
    """Judge K4: sink failures must never propagate and must trip the breaker."""

    def test_sink_failure_never_raises_and_trips_breaker(self) -> None:
        flow_logging.setup_logging(self.tmp)
        with mock.patch.object(flow_logging._Target, "write", side_effect=OSError("disk full")):
            flow_logging.emit("boom.evt", k=1)  # must not raise
        health = flow_logging.get_health()
        self.assertGreaterEqual(health["dropped"], 1)
        self.assertTrue(health["targets_disabled"])
        # after the breaker trips, further emits stay silent and safe
        flow_logging.emit("after.evt", k=2)
        flow_logging.emit_for("any", self.tmp, "after2.evt")
        self.assertLessEqual(flow_logging.get_health()["dropped"], 3)

    def test_cas_style_state_matches_baseline(self) -> None:
        """With logging broken, business code still gets the same result."""
        flow_logging.setup_logging(self.tmp)
        with mock.patch.object(flow_logging._Target, "write", side_effect=OSError("disk full")):
            result = None
            try:
                with flow_logging.bind_run(repo_root=str(self.tmp), run_id="biz"):
                    flow_logging.emit("biz.evt")
                result = "ok"
            except Exception as exc:  # pragma: no cover - the judge
                result = repr(exc)
        self.assertEqual(result, "ok")


class TestContextIsolation(FlowLoggingBase):
    """Judge K5: dropping the contextvar binding must fail this test."""

    def test_concurrent_runs_keep_separate_files(self) -> None:
        flow_logging.setup_logging(self.tmp)

        async def one(run_id: str) -> None:
            with flow_logging.bind_run(repo_root=str(self.tmp), run_id=run_id):
                await asyncio.sleep(0.01)
                flow_logging.emit("iso.evt", tag=run_id)
                await asyncio.sleep(0.01)
                flow_logging.emit("iso.evt2", tag=run_id)

        async def driver() -> None:
            await asyncio.gather(one("a1"), one("b2"))

        asyncio.run(driver())
        for run_id in ("a1", "b2"):
            records = self.read_jsonl(self.events_file(run_id))
            self.assertEqual(len(records), 2, run_id)
            self.assertTrue(all(rec["run_id"] == run_id for rec in records))
            self.assertFalse(self.events_file("a1").read_text(encoding="utf-8").find("b2") >= 0)
            self.assertFalse(self.events_file("b2").read_text(encoding="utf-8").find("a1") >= 0)


class TestRedaction(FlowLoggingBase):
    """Judge K6: removing the redaction rules must fail this test."""

    def test_secrets_never_reach_disk(self) -> None:
        token_gh = "ghp_" + "A" * 36
        token_gl = "glpat-" + "x" * 20
        run_token = "worker-run-42"
        with mock.patch.dict(
            os.environ,
            {"GITHUB_TOKEN": token_gh, "GITLAB_TOKEN": token_gl, "ADK_WORKER_TOKEN": run_token},
        ):
            flow_logging.setup_logging(self.tmp)
        private_key = "-----BEGIN PRIVATE KEY-----\nabc\ndef\n-----END PRIVATE KEY-----"
        with flow_logging.bind_run(repo_root=str(self.tmp), run_id="sec"):
            flow_logging.emit(
                "redact.evt",
                url="https://oauth2:topsecretvalue@gitlab.example/api",
                header="Authorization: Bearer abc.def-ghi-jkl",
                key_block=private_key,
                payload={"api_key": "sk-123456789012345678901234", "note": "safe"},
                worker_run_id=run_token,
                stdout_excerpt=f"push rejected: {token_gh} (remote: {token_gl})",
            )
        raw = self.events_file("sec").read_text(encoding="utf-8")
        self.assertNotIn(token_gh, raw)
        self.assertNotIn(token_gl, raw)
        self.assertNotIn("topsecretvalue", raw)
        self.assertNotIn("Bearer abc.def", raw)
        self.assertNotIn("PRIVATE", raw)
        self.assertNotIn("sk-123456789012345678901234", raw)
        self.assertIn("[REDACTED:api_key]", raw)
        self.assertIn("worker-run-42", raw)  # ADK_WORKER_TOKEN value is a run id, not a secret
        self.assertIn("note", raw)


class TestBounding(FlowLoggingBase):
    def test_field_truncation_marks_original_length(self) -> None:
        flow_logging.setup_logging(self.tmp)
        with flow_logging.bind_run(repo_root=str(self.tmp), run_id="trunc"):
            flow_logging.emit("trunc.evt", blob="x" * 5000, small="ok")
        rec = self.read_jsonl(self.events_file("trunc"))[0]
        self.assertEqual(rec["data"]["small"], "ok")
        blob = rec["data"]["blob"]
        self.assertTrue(blob["_truncated"])
        self.assertEqual(blob["_original_len"], 5000)
        self.assertEqual(len(blob["_head"]), 2000)

    def test_debug_level_uses_larger_cap(self) -> None:
        os.environ["ADK_LOG_LEVEL"] = "DEBUG"
        flow_logging.setup_logging(self.tmp)
        with flow_logging.bind_run(repo_root=str(self.tmp), run_id="dbg"):
            flow_logging.emit("dbg.evt", level=10, blob="x" * 5000)
        rec = self.read_jsonl(self.events_file("dbg"))[0]
        self.assertIsInstance(rec["data"]["blob"], str)


class TestServerRotation(FlowLoggingBase):
    def test_server_log_rotates_at_cap(self) -> None:
        flow_logging.setup_logging(self.tmp)
        with mock.patch.object(flow_logging, "_SERVER_ROTATE_BYTES", 1500):
            for i in range(6):
                flow_logging.emit("rot.evt", pad="y" * 800, i=i)
        self.assertTrue(self.server_file().exists())
        rotated = self.tmp / ".adk" / "logs" / "server.jsonl.1"
        self.assertTrue(rotated.exists(), "rotation should have produced server.jsonl.1")
        self.assertLess(self.server_file().stat().st_size, 1500 * 3)


class TestArtifacts(FlowLoggingBase):
    def test_artifact_written_and_redacted(self) -> None:
        flow_logging.setup_logging(self.tmp)
        with flow_logging.bind_run(repo_root=str(self.tmp), run_id="art"):
            path = flow_logging.write_artifact("worker-stdout.json", '{"out": "ok"}')
        self.assertTrue(path)
        content = Path(path).read_text(encoding="utf-8")
        self.assertEqual(content, '{"out": "ok"}')
        self.assertIn("artifacts", path.replace("\\", "/"))

    def test_artifact_cap_skips_when_exceeded(self) -> None:
        flow_logging.setup_logging(self.tmp)
        with mock.patch.object(flow_logging, "_ARTIFACT_CAP_BYTES", 100):
            with flow_logging.bind_run(repo_root=str(self.tmp), run_id="cap"):
                first = flow_logging.write_artifact("a.txt", "x" * 80)
                second = flow_logging.write_artifact("b.txt", "x" * 80)
        self.assertTrue(first)
        self.assertEqual(second, "")
        self.assertGreaterEqual(flow_logging.get_health()["dropped"], 1)


class TestReadRunLog(FlowLoggingBase):
    def _seed(self) -> None:
        flow_logging.setup_logging(self.tmp)
        with flow_logging.bind_run(repo_root=str(self.tmp), run_id="rd"):
            flow_logging.emit("worker.round", outcome="ok")
            flow_logging.emit("subprocess.end", returncode=0)
            flow_logging.emit("gate.decision", level=30, route="escalated")

    def test_filters_and_timeline(self) -> None:
        self._seed()
        res = flow_logging.read_run_log("rd", repo_root=self.tmp, event="gate.decision")
        self.assertTrue(res["exists"])
        self.assertEqual(res["total"], 1)
        self.assertEqual(res["records"][0]["data"]["route"], "escalated")

        res = flow_logging.read_run_log("rd", repo_root=self.tmp, level="WARNING")
        self.assertEqual(res["total"], 1)

        res = flow_logging.read_run_log("rd", repo_root=self.tmp, grep="subprocess")
        self.assertEqual(res["total"], 1)

        res = flow_logging.read_run_log("rd", repo_root=self.tmp, format="timeline")
        self.assertIn("gate.decision", res["timeline"])
        self.assertIn("worker.round", res["timeline"])

    def test_missing_run_returns_exists_false(self) -> None:
        flow_logging.setup_logging(self.tmp)
        res = flow_logging.read_run_log("ghost", repo_root=self.tmp)
        self.assertFalse(res["exists"])
        self.assertEqual(res["records"], [])


class TestRetention(FlowLoggingBase):
    def test_old_run_dirs_swept_recent_kept(self) -> None:
        runs_dir = self.tmp / ".adk" / "logs" / "runs"
        old = runs_dir / "oldrun"
        old.mkdir(parents=True)
        (old / "events.jsonl").write_text("{}", encoding="utf-8")
        fresh = runs_dir / "fresh"
        fresh.mkdir(parents=True)
        past = time.time() - 2 * 86400
        os.utime(old, (past, past))
        os.environ["ADK_LOG_RETENTION_DAYS"] = "1"
        flow_logging.setup_logging(self.tmp)
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())

    def test_retention_zero_keeps_everything(self) -> None:
        runs_dir = self.tmp / ".adk" / "logs" / "runs"
        old = runs_dir / "oldrun"
        old.mkdir(parents=True)
        past = time.time() - 400 * 86400
        os.utime(old, (past, past))
        os.environ["ADK_LOG_RETENTION_DAYS"] = "0"
        flow_logging.setup_logging(self.tmp)
        self.assertTrue(old.exists())


if __name__ == "__main__":
    unittest.main()
