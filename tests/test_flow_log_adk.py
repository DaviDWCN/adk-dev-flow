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


class TestDirectInstrumentation(unittest.IsolatedAsyncioTestCase):
    """Issue #16: worker / critic / verify / gate emit records and artifacts."""

    def setUp(self) -> None:
        import subprocess
        import tempfile

        def _git(cwd: Path, *args: str) -> str:
            res = subprocess.run(
                ["git", "-C", str(cwd), "-c", "user.name=Tester", "-c", "user.email=t@e.com", *args],
                capture_output=True, text=True, check=True,
            )
            return res.stdout.strip()

        self._tmp_ctx = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp_ctx.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        _git(self.repo, "init", "-b", "main")
        (self.repo / "src" / "mypkg").mkdir(parents=True)
        (self.repo / "tests").mkdir()
        (self.repo / "src" / "mypkg" / "__init__.py").write_text(
            "def solve() -> int:\n    return 0\n", encoding="utf-8"
        )
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", "chore: baseline")

        flow_logging.reset_logging_state()
        flow_logging.setup_logging(self.repo)
        # LIFO: reset closes cached handles before the temp dir is removed
        self.addCleanup(self._tmp_ctx.cleanup)
        self.addCleanup(flow_logging.reset_logging_state)

    def _shim(self, body: str) -> Path:
        shim = self.root / "shim_worker.py"
        shim.write_text(body, encoding="utf-8")
        return shim

    async def test_zero_change_run_records_worker_verify_gate_chain(self) -> None:
        from adk_dev_flow.forge_client import GitLabClient
        from adk_dev_flow.mcp_server import FlowService
        from adk_dev_flow.models import AtomicTask, SpecContract
        from adk_dev_flow.workflow import execute_workflow_run
        import os as _os
        import sys as _sys
        from unittest.mock import patch

        shim = self._shim(
            "import json, sys\n"
            "_ = sys.stdin.read() if '-p' in sys.argv and sys.argv[-1] == '-p' else ''\n"
            "print(json.dumps({'changed_files': [], 'summary': 'inspected only'}))\n"
        )
        store = StateStore(self.repo)
        service = FlowService(self.repo, store, GitLabClient())
        run_id = (await service.flow_init("Noop worker logging test"))["run_id"]
        spec = SpecContract(
            title="Zero change with logging",
            summary="Verify worker/verify/gate records",
            allowed_paths=["src/mypkg/"],
            acceptance_test_path="tests/test_solve.py",
            acceptance_test_code="from src.mypkg import solve\ndef test_solve():\n    assert solve() == 42\n",
            require_tdd_red=True,
            require_mutation_gate=False,
            tasks=[AtomicTask(id="T1", title="Solve", description="Return 42", target_files=["src/mypkg/__init__.py"])],
        )
        service.flow_lock_spec(run_id, spec, strict_prelock=False)

        env = {
            "ADK_WORKER_PROVIDER": "codebuddy",
            "CODEBUDDY_BIN": _sys.executable,
            "CODEBUDDY_BIN_ARGS": json.dumps([str(shim)]),
            "CODEBUDDY_USE_STDIN": "1",
            "ADK_TEST_CMD": f'"{_sys.executable}" -m pytest -q {{test_path}}',
            "ADK_LINT_CMD": "skip",
            "ADK_MAX_RETRIES": "3",
        }
        with patch.dict(_os.environ, env, clear=False):
            await execute_workflow_run(self.repo, store, GitLabClient(), run_id)

        self.assertEqual(store.get_run(run_id)["status"], "ESCALATED")
        events = _read_events(self.repo, run_id)
        names = [rec["event"] for rec in events]

        self.assertIn("run.start", names)
        self.assertIn("worker.round.start", names)
        worker_rounds = [rec for rec in events if rec["event"] == "worker.round"]
        self.assertTrue(worker_rounds and worker_rounds[0]["data"]["outcome"] == "ok")
        self.assertIn("subprocess.end", names)
        verifies = [rec for rec in events if rec["event"] == "verify.round"]
        self.assertTrue(verifies and verifies[0]["data"]["outcome"] == "failed")
        self.assertTrue(verifies[0]["data"]["zero_change"] is True)
        gates = [rec for rec in events if rec["event"] == "gate.decision"]
        self.assertTrue(gates)
        self.assertEqual(gates[-1]["data"]["route"], "escalated")
        self.assertEqual(gates[-1]["data"]["reason"], "zero_change")
        transitions = [rec for rec in events if rec["event"] == "status.transition"]
        self.assertTrue(any(rec["data"]["to_status"] == "ESCALATED" for rec in transitions))

        artifacts_dir = self.repo / ".adk" / "logs" / "runs" / run_id / "artifacts"
        self.assertTrue((artifacts_dir / "000001-worker-prompt.txt").exists()
                        or any(p.name.endswith("worker-prompt.txt") for p in artifacts_dir.iterdir()))
        self.assertTrue(any(p.name.endswith("worker-stdout.json") for p in artifacts_dir.iterdir()))
        self.assertTrue(any(p.name.endswith("combined_err.txt") for p in artifacts_dir.iterdir()))

    async def test_worker_round_artifacts_written_on_unit_call(self) -> None:
        from adk_dev_flow import codebuddy_bridge
        from adk_dev_flow.subproc import CommandResult

        async def fake_run(cmd, **kwargs):
            return CommandResult(
                returncode=0,
                stdout=json.dumps({"changed_files": ["a.py"], "summary": "done"}),
                stderr="",
                timed_out=False,
            )

        worktree = self.repo
        with mock.patch.object(codebuddy_bridge, "run_subprocess_safe", side_effect=fake_run):
            with flow_logging.bind_run(repo_root=str(self.repo), run_id="unitw", attempt=1):
                result = await codebuddy_bridge.run_codebuddy_worker(
                    worktree=worktree, prompt="实现它", run_id="unitw",
                    allowed_paths=["src/"], locked_tests=["tests/t.py"], max_turns=5,
                )
        self.assertEqual(result["changed_files"], ["a.py"])
        events = _read_events(self.repo, "unitw")
        self.assertIn("worker.round.start", [rec["event"] for rec in events])
        rounds = [rec for rec in events if rec["event"] == "worker.round"]
        self.assertEqual(rounds[0]["data"]["outcome"], "ok")
        self.assertEqual(rounds[0]["attempt"], 1)
        artifacts = self.repo / ".adk" / "logs" / "runs" / "unitw" / "artifacts"
        self.assertTrue(any(p.name.endswith("worker-prompt.txt") for p in artifacts.iterdir()))
        prompt_content = next(p for p in artifacts.iterdir() if p.name.endswith("worker-prompt.txt")).read_text(encoding="utf-8")
        self.assertEqual(prompt_content, "实现它")

    async def test_critic_call_records_prompt_and_response(self) -> None:
        from adk_dev_flow import codebuddy_bridge
        from adk_dev_flow.subproc import CommandResult
        from google.adk.models.llm_request import LlmRequest

        async def fake_run(cmd, **kwargs):
            return CommandResult(
                returncode=0, stdout='{"approved": true}', stderr="", timed_out=False
            )

        with mock.patch.object(codebuddy_bridge, "run_subprocess_safe", side_effect=fake_run):
            llm = codebuddy_bridge.CodeBuddyLlm()
            req = LlmRequest(
                model="codebuddy-critic",
                contents=[types.Content(role="user", parts=[types.Part(text="审查这个")])],
            )
            with flow_logging.bind_run(repo_root=str(self.repo), run_id="critic1", phase="prelock"):
                responses = [resp async for resp in llm.generate_content_async(req, stream=False)]
        self.assertEqual(len(responses), 1)
        events = _read_events(self.repo, "critic1")
        names = [rec["event"] for rec in events]
        self.assertIn("critic.call.start", names)
        calls = [rec for rec in events if rec["event"] == "critic.call"]
        self.assertEqual(calls[0]["data"]["outcome"], "ok")
        self.assertTrue(calls[0]["data"]["parse_ok"])
        artifacts = self.repo / ".adk" / "logs" / "runs" / "critic1" / "artifacts"
        self.assertTrue(any(p.name.endswith("critic-prompt.txt") for p in artifacts.iterdir()))
        self.assertTrue(any(p.name.endswith("critic-response.txt") for p in artifacts.iterdir()))


if __name__ == "__main__":
    unittest.main()
