"""The extracted graphs keep the ADK node names and route keys."""

from __future__ import annotations

import tempfile
import types
import unittest
from pathlib import Path

from adk_flow_core import StateStore
from adk_flow_orchestrator import DevPipeline
from adk_flow_workflow import host
from adk_flow_workflow.builders import build_dev_workflow, build_prelock_workflow


def _names(workflow) -> set[str]:
    found: set[str] = set()
    for edge in workflow.edges:
        for item in edge:
            if callable(item):
                found.add(item.__name__)
            elif isinstance(item, dict):
                found.update(item)
                for target in item.values():
                    if callable(target):
                        found.add(target.__name__)
    return found


class WorkflowShapeTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        stub = types.ModuleType("workflow_host_stub")
        stub.pipeline = DevPipeline
        self._previous_host = host.bind(stub)
        self.store = StateStore(self.repo)

    def tearDown(self) -> None:
        host.bind(self._previous_host)
        self._tmp.cleanup()

    def test_dev_graph_names_and_routes(self) -> None:
        workflow = build_dev_workflow(self.repo, self.store, object(), "run-1")
        self.assertEqual(workflow.name, "deterministic_python_dev_workflow")
        self.assertEqual(
            _names(workflow),
            {
                "prepare_worktree_node",
                "execute_worker_node",
                "verify_python_node",
                "publish_mr_node",
                "escalate_node",
                "retry",
                "passed",
                "escalated",
            },
        )

    def test_prelock_graph_names_and_routes(self) -> None:
        workflow = build_prelock_workflow(self.repo, self.store, "run-1")
        self.assertEqual(workflow.name, "deterministic_prelock_workflow")
        self.assertEqual(
            _names(workflow),
            {
                "prelock_impact_node",
                "prelock_preflight_node",
                "prelock_critic_node",
                "prelock_failed_node",
                "passed",
                "failed",
            },
        )


if __name__ == "__main__":
    unittest.main()
