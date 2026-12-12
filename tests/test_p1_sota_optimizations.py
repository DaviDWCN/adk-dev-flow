from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from adk_dev_flow import codebuddy_bridge, flow_logging
from adk_dev_flow.mcp_server import FlowService
from adk_dev_flow.models import AtomicTask, ReviewVerdict, SpecContract
from adk_dev_flow.state_store import StateStore
from adk_dev_flow.subproc import CommandResult


class TestP1TokenCostObservability(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cwd = Path(self._tmp.name).resolve()
        (self.cwd / ".adk").mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_extract_cli_usage_and_summarize_run_usage(self) -> None:
        raw_cli = json.dumps(
            [
                {"type": "assistant", "message": {"role": "assistant", "content": []}},
                {
                    "type": "result",
                    "result": json.dumps({"changed_files": ["src/a.py"], "summary": "done"}),
                    "total_cost_usd": 0.0125,
                    "num_turns": 4,
                    "usage": {
                        "input_tokens": 1200,
                        "output_tokens": 350,
                        "cache_read_input_tokens": 800,
                    },
                },
            ]
        )
        usage = codebuddy_bridge.extract_cli_usage(raw_cli)
        self.assertEqual(usage["input_tokens"], 1200)
        self.assertEqual(usage["output_tokens"], 350)
        self.assertEqual(usage["cached_tokens"], 800)
        self.assertEqual(usage["total_tokens"], 1550)
        self.assertAlmostEqual(usage["cost_usd"], 0.0125)
        self.assertEqual(usage["num_turns"], 4)

        run_id = "run-usage-1"
        log_dir = self.cwd / ".adk" / "logs" / "runs" / run_id
        log_dir.mkdir(parents=True)
        events = [
            {
                "event": "worker.round",
                "data": {
                    "duration_ms": 1500.0,
                    "input_tokens": 1000,
                    "output_tokens": 200,
                    "cached_tokens": 500,
                    "total_tokens": 1200,
                    "cost_usd": 0.01,
                },
            },
            {
                "event": "critic.call",
                "data": {
                    "duration_ms": 500.0,
                    "input_tokens": 400,
                    "output_tokens": 100,
                    "total_tokens": 500,
                    "cost_usd": 0.005,
                },
            },
        ]
        (log_dir / "events.jsonl").write_text(
            "\n".join(json.dumps(e) for e in events) + "\n",
            encoding="utf-8",
        )
        summary = flow_logging.summarize_run_usage(self.cwd, run_id)
        self.assertEqual(summary["calls"], 2)
        self.assertEqual(summary["input_tokens"], 1400)
        self.assertEqual(summary["output_tokens"], 300)
        self.assertEqual(summary["cached_tokens"], 500)
        self.assertEqual(summary["total_tokens"], 1700)
        self.assertAlmostEqual(summary["cost_usd"], 0.015)

    async def test_run_codebuddy_worker_attaches_usage_to_result(self) -> None:
        raw_cli = json.dumps(
            {
                "result": json.dumps({"changed_files": ["src/a.py"], "summary": "ok"}),
                "total_cost_usd": 0.004,
                "num_turns": 2,
                "usage": {"input_tokens": 300, "output_tokens": 120},
            }
        )

        async def fake_subproc(cmd, *, cwd=None, env=None, timeout_sec=60.0, stdin_text=None):
            return CommandResult(returncode=0, stdout=raw_cli, stderr="")

        with patch("adk_dev_flow.codebuddy_bridge.run_subprocess_safe", side_effect=fake_subproc):
            res = await codebuddy_bridge.run_codebuddy_worker(
                worktree=self.cwd,
                prompt="do task",
                run_id="run-u2",
                allowed_paths=["src"],
                locked_tests=["tests/test_a.py"],
            )
        self.assertIn("usage", res)
        self.assertEqual(res["usage"]["total_tokens"], 420)


class TestP1DistillationGovernance(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.wt = Path(self._tmp.name).resolve()
        (self.wt / "src").mkdir(parents=True)
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", "init"],
            cwd=self.wt,
            check=True,
            capture_output=True,
        )
        (self.wt / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=self.wt, check=True, capture_output=True)
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "init"],
            cwd=self.wt,
            check=True,
            capture_output=True,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    async def test_save_distilled_knowledge_deduplicates_by_error_sig_and_increments_hits(self) -> None:
        from adk_dev_flow.workflow import _load_okf_rules, save_distilled_knowledge

        spec1 = SpecContract(
            title="Fix zero div",
            summary="Guard denominator",
            allowed_paths=["src/a.py"],
            acceptance_test_path="tests/test_a.py",
            acceptance_test_code="def test_ok():\n    assert True\n",
            tasks=[AtomicTask(id="T1", title="Fix", description="Fix", target_files=["src/a.py"])],
        )
        verdict = ReviewVerdict(approved=True, summary="Passed", blocking_issues=[])

        f1 = await save_distilled_knowledge(
            spec=spec1,
            worktree=self.wt,
            run_id="run11111aaaa",
            verdict=verdict,
            attempt=1,
            last_error_log="ZeroDivisionError: division by zero",
            error_sig="sig-zerodiv-001",
            fix_diff_stat=" src/a.py | 2 +-",
        )
        f2 = await save_distilled_knowledge(
            spec=spec1,
            worktree=self.wt,
            run_id="run22222bbbb",
            verdict=verdict,
            attempt=2,
            last_error_log="ZeroDivisionError: division by zero",
            error_sig="sig-zerodiv-001",
            fix_diff_stat=" src/a.py | 3 ++-",
        )
        self.assertIsNotNone(f1)
        self.assertEqual(f1, f2, "Duplicate error_sig should update existing proposal in place")
        proposal_files = list((self.wt / ".adk" / "knowledge" / "proposals").glob("learned_*.md"))
        self.assertEqual(len(proposal_files), 1)
        text = proposal_files[0].read_text(encoding="utf-8")
        self.assertIn("hit_count: 2", text)
        self.assertIn("status: proposed", text)
        self.assertIn("Fix Diff Summary", text)

        loaded = _load_okf_rules(self.wt, self.wt, allowed_paths=["src/a.py"])
        self.assertNotIn("Fix zero div", loaded)


class TestP1ConflictDetectionAndReplayHarness(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name).resolve()
        (self.repo / "src" / "app").mkdir(parents=True)
        (self.repo / "tests").mkdir(parents=True)
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", "init"],
            cwd=self.repo,
            check=True,
            capture_output=True,
        )
        (self.repo / "src" / "app" / "__init__.py").write_text("", encoding="utf-8")
        (self.repo / "src" / "app" / "calc.py").write_text(
            "def mul(a: int, b: int) -> int:\n    return 0\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True, capture_output=True)
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "init"],
            cwd=self.repo,
            check=True,
            capture_output=True,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    async def test_flow_lock_spec_warns_on_overlapping_active_allowed_paths(self) -> None:
        store = StateStore(self.repo)
        svc = FlowService(self.repo, store)
        r1 = (await svc.flow_init("Task 1"))["run_id"]
        r2 = (await svc.flow_init("Task 2"))["run_id"]

        spec1 = SpecContract(
            title="Update calc 1",
            summary="s1",
            allowed_paths=["src/app/calc.py"],
            acceptance_test_path="tests/test_1.py",
            acceptance_test_code="def test_1():\n    assert True\n",
            tasks=[AtomicTask(id="T1", title="t", description="d", target_files=["src/app/calc.py"])],
            require_tdd_red=False,
            require_mutation_gate=False,
        )
        res1 = svc.flow_lock_spec(r1, spec1, strict_prelock=False)
        self.assertNotIn("path_conflicts", res1)

        spec2 = SpecContract(
            title="Update calc 2",
            summary="s2",
            allowed_paths=["src/app"],
            acceptance_test_path="tests/test_2.py",
            acceptance_test_code="def test_2():\n    assert True\n",
            tasks=[AtomicTask(id="T2", title="t", description="d", target_files=["src/app/calc.py"])],
            require_tdd_red=False,
            require_mutation_gate=False,
        )
        res2 = svc.flow_lock_spec(r2, spec2, strict_prelock=False)
        self.assertIn("path_conflicts", res2)
        self.assertEqual(res2["path_conflicts"][0]["run_id"], r1)
        self.assertIn("conflict_warning", res2)

    async def test_eval_replay_harness_runs_tasks_and_aggregates_metrics(self) -> None:
        from adk_dev_flow.eval_harness import ReplayTask, evaluate_replay_tasks

        task = ReplayTask(
            task_id="eval-mul-1",
            title="Implement mul",
            summary="Multiply two ints",
            allowed_paths=["src/app/calc.py"],
            acceptance_test_path="tests/test_mul.py",
            acceptance_test_code=(
                "from src.app.calc import mul\n\n"
                "def test_mul():\n"
                "    assert mul(3, 4) == 12\n"
            ),
            tasks=[AtomicTask(id="T1", title="mul", description="implement mul", target_files=["src/app/calc.py"])],
            require_tdd_red=True,
        )

        class _PassingProvider:
            async def run_worker(self, *, worktree, **kwargs):
                (worktree / "src" / "app" / "calc.py").write_text(
                    "def mul(a: int, b: int) -> int:\n    return a * b\n",
                    encoding="utf-8",
                )
                return {
                    "changed_files": ["src/app/calc.py"],
                    "summary": "implemented mul",
                    "usage": {"input_tokens": 100, "output_tokens": 50, "total_tokens": 150, "cost_usd": 0.002},
                }

        with patch("adk_dev_flow.workflow.get_worker_provider", return_value=_PassingProvider()):
            with patch.dict(os.environ, {"ADK_LINT_CMD": "skip"}, clear=False):
                summary = await evaluate_replay_tasks(self.repo, [task])

        self.assertEqual(summary.total, 1)
        self.assertEqual(summary.passed, 1)
        self.assertEqual(summary.pass_rate, 1.0)
        self.assertTrue(summary.results[0].passed)
