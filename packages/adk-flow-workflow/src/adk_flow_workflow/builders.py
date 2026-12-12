"""Google ADK ``Workflow`` builders for the dev run and the pre-lock run.

The node functions live in ``nodes``. Each builder binds them to one
``RunScope`` and places wrappers on the graph. The wrapper's ``__name__`` is
the node name Google ADK and the tests use.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from adk_flow_workflow import _exec
from adk_flow_workflow.host import rt
from adk_flow_workflow.nodes import (
    escalate_node,
    execute_worker_node,
    prelock_critic_node,
    prelock_failed_node,
    prelock_impact_node,
    prelock_preflight_node,
    prepare_worktree_node,
    publish_mr_node,
    verify_python_node,
)
from adk_flow_workflow.prelude import START, StateStore, Workflow
from adk_flow_workflow.scope import RunScope


def bind_node(scope: RunScope, fn: Any) -> Any:
    async def node(node_input: Any) -> Any:
        return await fn(scope, node_input)

    node.__name__ = fn.__name__
    node.__doc__ = fn.__doc__
    return node


def build_dev_workflow(
    repo_root: Path,
    store: StateStore,
    gl: Any,
    run_id: str,
    human_hint: str | None = None,
) -> Workflow:
    """Build the dev workflow for one run.

    Edges: START → prepare_worktree_node → execute_worker_node → verify_python_node.
    ``verify_python_node`` routes ``retry`` back to the worker, ``passed`` to
    ``publish_mr_node``, and ``escalated`` to ``escalate_node``.
    """
    scope = RunScope(
        repo_root=repo_root,
        store=store,
        forge=gl,
        run_id=run_id,
        human_hint=human_hint,
        verification={},
        pipeline=rt().pipeline(repo_root, store=store, forge=gl),
    )
    prepare = bind_node(scope, prepare_worktree_node)
    worker = bind_node(scope, execute_worker_node)
    verify = bind_node(scope, verify_python_node)
    publish = bind_node(scope, publish_mr_node)
    escalate = bind_node(scope, escalate_node)
    return Workflow(
        name="deterministic_python_dev_workflow",
        edges=[
            (START, prepare, worker, verify),
            (
                verify,
                {
                    "retry": worker,
                    "passed": publish,
                    "escalated": escalate,
                },
            ),
        ],
    )


def build_prelock_workflow(repo_root: Path, store: StateStore, run_id: str) -> Workflow:
    """Build the pre-lock workflow (impact, red preflight, critic) up to human review."""
    scope = RunScope(
        repo_root=repo_root,
        store=store,
        forge=None,
        run_id=run_id,
        verification={},
        pipeline=None,
    )
    impact = bind_node(scope, prelock_impact_node)
    preflight = bind_node(scope, prelock_preflight_node)
    critic = bind_node(scope, prelock_critic_node)
    failed = bind_node(scope, prelock_failed_node)
    return Workflow(
        name="deterministic_prelock_workflow",
        edges=[
            (START, impact, preflight),
            (
                preflight,
                {
                    "passed": critic,
                    "failed": failed,
                },
            ),
        ],
    )


_exec.build_dev_workflow = build_dev_workflow
_exec.build_prelock_workflow = build_prelock_workflow

execute_workflow_run = _exec.execute_workflow_run
execute_prelock_workflow = _exec.execute_prelock_workflow
