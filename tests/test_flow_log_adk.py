"""ADK integration judges for flow logging (issue #15).

- crash: node errors + full traceback land on disk before the run escalates
- plugin guard: an internal logging bug must not break the run; a callback that
  raises outright DOES kill the run (documented ADK semantics, plugin_manager.py:343)
"""

from __future__ import annotations

import asyncio
import json
import logging
import warnings
import unittest
from pathlib import Path
from unittest import mock

from google.adk import Workflow
from google.adk.sessions import InMemorySessionService
from google.adk.workflow import START
from google.genai import types

from adk_dev_flow import flow_logging, workflow as workflow_module
from adk_dev_flow import flow_log_adapters
from adk_dev_flow.flow_log_adapters import make_adk_runner
from adk_dev_flow.state_store import StateStore


def _read_events(tmp: Path, run_id: str) -> list[dict]:
    path = tmp / ".adk" / "logs" / "runs" / run_id / "events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _ok_node(node_input):
    return {"n": 1}


def _next_node(node_input):
    return {"n": node_input["n"] + 1}


def _boom_node(node_input):
    raise RuntimeError("boom")


def _ok_workflow():
    return Workflow(name="okwf", edges=[(START, _ok_node, _next_node)])


def _boom_workflow():
    return Workflow(name="boomwf", edges=[(START, _ok_node, _boom_node)])


def _msg() -> types.Content:
    return types.Content(role="user", parts=[types.Part(text='{"hello": 1}')])


class _Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmp_ctx = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp_ctx.name)
        flow_logging.reset_logging_state()
        flow_logging.setup_logging(self.tmp)
        # LIFO: reset closes cached file handles before the temp dir is removed
        self.addCleanup(self._tmp_ctx.cleanup)
        self.addCleanup(flow_logging.reset_logging_state)

    async def _run_workflow(self, wf, run_id: str) -> None:
        svc = InMemorySessionService()
        session_id = f"s-{run_id}"
        await svc.create_session(app_name="adk_dev_flow", user_id="developer", session_id=session_id)
        runner = make_adk_runner(wf, svc)
        with flow_logging.bind_run(repo_root=str(self.tmp), run_id=run_id, phase="test"):
            async for _ in runner.run_async(
                user_id="developer", session_id=session_id, new_message=_msg()
            ):
                pass


class TestCrashCapture(_Base):
    async def test_node_error_and_run_crash_landed_before_escalation(self) -> None:
        store = StateStore(self.tmp)
        store.create_run("crashrun")
        store.update_run("crashrun", spec_json="{}")

        with mock.patch.object(
            workflow_module, "build_dev_workflow", side_effect=lambda *a, **kw: _boom_workflow()
        ):
            # execute_workflow_run swallows node failures into ESCALATED (by design);
            # the judge is that the evidence is on disk before that happens.
            await workflow_module.execute_workflow_run(
                self.tmp, store, gl=None, run_id="crashrun"
            )
        self.assertEqual(store.get_run("crashrun")["status"], "ESCALATED")

        events = _read_events(self.tmp, "crashrun")
        names = [rec["event"] for rec in events]
        self.assertIn("run.start", names)
        node_errors = [rec for rec in events if rec["event"] == "node.error"]
        self.assertTrue(node_errors, "node.error must be recorded")
        self.assertEqual(node_errors[0]["data"]["error_code"], "RuntimeError")
        self.assertIn("boom", node_errors[0]["data"]["node_path"])
        crashes = [rec for rec in events if rec["event"] == "run.crash"]
        self.assertTrue(crashes, "run.crash must be recorded")
        self.assertIn("Traceback", crashes[0]["exc"] or "")
        self.assertIn("boom", crashes[0]["exc"])

    async def test_normal_run_records_node_ends(self) -> None:
        store = StateStore(self.tmp)
        store.create_run("okrun")
        store.update_run("okrun", spec_json="{}")

        with mock.patch.object(
            workflow_module, "build_dev_workflow", side_effect=lambda *a, **kw: _ok_workflow()
        ):
            await workflow_module.execute_workflow_run(self.tmp, store, gl=None, run_id="okrun")

        events = _read_events(self.tmp, "okrun")
        node_ends = [rec for rec in events if rec["event"] == "node.end"]
        self.assertGreaterEqual(len(node_ends), 2)
        self.assertTrue(all("node_path" in rec["data"] for rec in node_ends))
        self.assertIn("run.end", [rec["event"] for rec in events])


class TestPluginGuard(_Base):
    """Judge K1: removing the per-callback try/except must fail the first test."""

    async def test_plugin_internal_bug_does_not_break_run(self) -> None:
        with mock.patch.object(flow_log_adapters, "_summarize_output", side_effect=OSError("log bug")):
            await self._run_workflow(_ok_workflow(), "guardrun")  # must not raise
        events = _read_events(self.tmp, "guardrun")
        self.assertIn("run.end", [rec["event"] for rec in events])
        self.assertEqual(flow_logging.get_health()["dropped"], 0)

    async def test_callback_raise_is_run_killing_documentation(self) -> None:
        svc = InMemorySessionService()
        await svc.create_session(app_name="adk_dev_flow", user_id="developer", session_id="s-x")
        runner = make_adk_runner(_ok_workflow(), svc)
        plugin = runner.app.plugins[0]

        async def raising_callback(**kwargs):
            raise OSError("log disk full")

        plugin.before_run_callback = raising_callback  # bypasses the internal guard on purpose
        with self.assertRaises(RuntimeError):
            async for _ in runner.run_async(
                user_id="developer", session_id="s-x", new_message=_msg()
            ):
                pass


class TestRegistration(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmp_ctx = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp_ctx.name)
        flow_logging.reset_logging_state()
        flow_logging.setup_logging(self.tmp)
        # LIFO: reset closes cached file handles before the temp dir is removed
        self.addCleanup(self._tmp_ctx.cleanup)
        self.addCleanup(flow_logging.reset_logging_state)

    async def test_app_path_registers_plugin_without_deprecation(self) -> None:
        svc = InMemorySessionService()
        await svc.create_session(app_name="adk_dev_flow", user_id="developer", session_id="s-d")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            runner = make_adk_runner(_ok_workflow(), svc)
            async for _ in runner.run_async(
                user_id="developer", session_id="s-d", new_message=_msg()
            ):
                pass
        self.assertTrue(runner.app.plugins, "App path must carry FlowLogPlugin")
        self.assertFalse(
            any("deprecated" in str(item.message).lower() for item in caught),
            [str(item.message) for item in caught],
        )


if __name__ == "__main__":
    unittest.main()
