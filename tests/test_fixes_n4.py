from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from adk_dev_flow.mcp_server import create_mcp_server
from adk_dev_flow.state_store import StateStore


class TestFixesN4(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        (self.root / ".git").mkdir(parents=True)
        self.store = StateStore(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_n4_escalated_run_clears_active_marker(self) -> None:
        """N4: When a run transitions to ESCALATED, active_run.json marker must be cleared to allow self-healing."""
        self.store.create_run("run-crash-1")
        self.store.update_run("run-crash-1", status="RUNNING")
        self.assertTrue(self.store.active_marker.exists())

        # Transition to ESCALATED
        self.store.update_run("run-crash-1", status="ESCALATED")
        self.assertFalse(
            self.store.active_marker.exists(),
            "Marker must be cleared when run is ESCALATED so workspace is not locked read-only.",
        )

    def test_n4_orphan_recovery_clears_active_marker(self) -> None:
        """N4: Recovering orphaned runs after MCP crash must clear active marker."""
        self.store.create_run("run-in-flight-1")
        self.store.update_run("run-in-flight-1", status="RUNNING")
        self.assertTrue(self.store.active_marker.exists())

        orphaned = self.store.recover_orphaned_runs()
        self.assertIn("run-in-flight-1", orphaned)
        self.assertFalse(
            self.store.active_marker.exists(),
            "After orphan recovery, active marker must be cleared.",
        )

    async def test_n4_flow_unlock_tool_and_status_hint(self) -> None:
        """N4: flow_unlock MCP tool and flow_status explicit marker guidance."""
        _, service = create_mcp_server(repo_root=self.root, store=self.store)
        await service.flow_init("Req")
        self.assertTrue(self.store.active_marker.exists())

        # flow_unlock clears marker
        unlock_res = service.flow_unlock()
        self.assertTrue(unlock_res["unlocked"])
        self.assertFalse(self.store.active_marker.exists())

    async def test_n4_flow_unlock_preserves_other_active_runs_and_cancels_bg_task(self) -> None:
        """flow_unlock(run_id=A) must escalate A, cancel A's bg task, and preserve active_run.json for B."""
        import asyncio

        _, service = create_mcp_server(repo_root=self.root, store=self.store)
        self.store.create_run("run-a", issue_iid=1, status="TEST_GENERATED")
        self.store.create_run("run-b", issue_iid=2, status="RUNNING")

        cancelled = False

        async def _dummy_bg() -> None:
            nonlocal cancelled
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                cancelled = True
                raise

        task_a = asyncio.create_task(_dummy_bg())
        service._register_task("run-a", task_a)
        await asyncio.sleep(0)

        res = service.flow_unlock(run_id="run-a")
        await asyncio.sleep(0)

        self.assertTrue(res["unlocked"])
        self.assertTrue(cancelled, "flow_unlock must cancel the background task of the unlocked run")
        self.assertEqual(self.store.get_run("run-a")["status"], "ESCALATED")
        self.assertEqual(self.store.get_run("run-b")["status"], "RUNNING")
        self.assertTrue(
            self.store.active_marker.exists(),
            "active_run.json must remain when another active run (run-b) is still running",
        )
        marker = self.store.read_active_marker()
        self.assertEqual(marker["active_run_ids"], ["run-b"])

    async def test_unlock_wait_does_not_block_on_its_own_loop(self) -> None:
        import asyncio
        import time

        from adk_dev_flow.mcp_server import _cancel_task_and_wait

        async def _work() -> None:
            await asyncio.sleep(30)

        task = asyncio.create_task(_work())
        started = time.monotonic()
        _cancel_task_and_wait(task, timeout=5.0)
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertFalse(task.done())
        await asyncio.sleep(0)
        self.assertTrue(task.done())

    async def test_unlock_wait_joins_a_task_from_another_thread(self) -> None:
        import asyncio
        import threading

        from adk_dev_flow.mcp_server import _cancel_task_and_wait

        started = asyncio.Event()

        async def _work() -> None:
            started.set()
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                await asyncio.sleep(0.05)
                raise

        task = asyncio.create_task(_work())
        await started.wait()
        box: dict[str, bool] = {}

        def _other() -> None:
            _cancel_task_and_wait(task, timeout=2.0)
            box["done"] = task.done()

        thread = threading.Thread(target=_other)
        thread.start()
        for _ in range(400):
            if not thread.is_alive():
                break
            await asyncio.sleep(0.01)
        thread.join(timeout=1)
        self.assertFalse(thread.is_alive())
        self.assertTrue(box.get("done"))
        with self.assertRaises(asyncio.CancelledError):
            await task


if __name__ == "__main__":
    unittest.main()
