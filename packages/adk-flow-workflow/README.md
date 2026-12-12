---
type: OpsGuide
title: adk-flow-workflow
status: active
date: '2026-12-12'
stage: package
---

# adk-flow-workflow

Google ADK 2.x workflows for the deterministic Python development pipeline. This package owns the graph: node functions, conditional routes, and the two runners. The application (`adk_dev_flow.workflow`) binds logging, the worker, and subprocess helpers, then re-exports the same names.

## When to use it

Use this package when you need the dev graph or the pre-lock graph without going through the MCP server. The dev graph takes a locked spec and drives worktree, worker, verification, and forge delivery. The pre-lock graph stops at human review.

Node inputs, routes, and the status writer are specified in [docs/workflow.md](docs/workflow.md).

## Define the workflow

```python
from adk_flow_core import StateStore
from adk_flow_orchestrator import DevPipeline
from adk_flow_workflow import host
from adk_flow_workflow.builders import build_dev_workflow, execute_workflow_run

host.bind(app_module)  # app_module.pipeline is DevPipeline; see Host below
store = StateStore(repo_root)
workflow = build_dev_workflow(repo_root, store, forge, run_id)
```

`build_dev_workflow` returns a `google.adk.Workflow`:

| Edge | Route |
|---|---|
| `START` → `prepare_worktree_node` → `execute_worker_node` → `verify_python_node` | linear |
| `verify_python_node` | `retry` → worker, `passed` → `publish_mr_node`, `escalated` → `escalate_node` |

`build_prelock_workflow` is the other graph:

| Edge | Route |
|---|---|
| `START` → `prelock_impact_node` → `prelock_preflight_node` | linear |
| `prelock_preflight_node` | `passed` → `prelock_critic_node`, `failed` → `prelock_failed_node` |

Workflow names are `deterministic_python_dev_workflow` and `deterministic_prelock_workflow`.

## Nodes

Each node is a module-level coroutine `(scope, node_input)`. The object placed on the `Workflow` is a wrapper with the same `__name__`. `scope` is a `RunScope`: `repo_root`, `store`, `forge`, `run_id`, `human_hint`, `verification`, `pipeline`. `verification` is one dict for the whole build; verify writes `record` and `ast_findings`, and publish reads them.

| Node | Reads | Writes | Returns |
|---|---|---|---|
| `prepare_worktree_node` | run row, spec payload | worktree, branch, locked test sha | dict for the worker |
| `execute_worker_node` | spec, attempt, human hint | status `RUNNING` or `REPAIRING` | dict for verify |
| `verify_python_node` | worktree diff, pytest, lint, AST | status `VERIFYING`, the run verification record | `Event` whose route is `retry`, `passed`, or `escalated` |
| `publish_mr_node` | verdict, verification record | forge outbox, status `FORGE_PENDING` or `MR_READY` | dict |
| `escalate_node` | escalation reason | status `ESCALATED` | dict |
| `prelock_impact_node` | spec | impact analysis on the run | dict |
| `prelock_preflight_node` | acceptance test | red evidence | `Event` `passed` or `failed` |
| `prelock_critic_node` | impact, red evidence | pre-critic report | dict |
| `prelock_failed_node` | error | prelock error on the run | dict |

Status changes go through `StateStore.apply(StatusCommand)`. The command is a compare-and-swap (`WHERE status IN (...)`) and the transition matrix is enforced. `ABORTED` and `MR_READY` are closed. A lost race keeps the status the other writer stored and still records the non-status fields when that is safe. `FORGE_PENDING` is the outbox: push or merge-request failure stays there, and `retry_forge_delivery` is the only retry.

## Run

```python
result = await execute_workflow_run(repo_root, store, forge, run_id, human_hint=None)
# {"run_id", "status", "mr_url", "head_sha"}

result = await execute_prelock_workflow(repo_root, store, run_id, spec, requirement="")
```

Both runners open an `InMemorySessionService` session and a `Runner` from the host (`make_adk_runner`). A dev-run crash escalates the run. A pre-lock run stops with the pre-lock payload on the store; it does not open a merge request.

## Host

Nodes call `rt().run_subprocess_safe`, `rt().get_worker_provider`, `rt().audit_ast_diff`, `rt().resolve_tool_command`, `rt().sync_worktree_dependencies`, `rt().flow_logging`, `rt().make_adk_runner`, `rt().CodeBuddyLlm`, and `rt().pipeline` when they run. `rt()` is the module passed to `host.bind`. `adk_dev_flow.workflow` binds itself before importing the graph, which is why `patch("adk_dev_flow.workflow.run_subprocess_safe")` still applies.

`pipeline` on that module is the `DevPipeline` class. The dev builder constructs `rt().pipeline(repo_root, store=store, forge=forge)`.

This package does not import `adk_dev_flow`.

## Split this directory into its own git repository

The workflow project is this directory. A second GitHub repository is not created from the monorepo tooling. To publish the directory as its own history:

```bash
git subtree split --prefix=packages/adk-flow-workflow -b adk-flow-workflow
```

That branch still depends on the other `adk-flow-*` packages (`core`, `graph`, `sandbox`, `forge`, `orchestrator`, `mutation`, `okf`) and on `google-adk`. Publish those, or keep this package inside the workspace, before installing it alone.

Node behavior, edge list, and route keys match the graph that used to live in `src/adk_dev_flow/workflow.py`. What changed is the boundary: a `RunScope` instead of a closure, call-time host lookup, and this document.
