---
type: OpsGuide
title: adk-flow-workflow graph
status: active
date: '2026-12-12'
stage: package
---

# Workflow

Google ADK terms below are the ones this package uses: `Workflow`, `START`, node, conditional edge, `Event`, `Runner`, session.

## Introduction

Two workflows share one engine.

* **Dev** (`deterministic_python_dev_workflow`) runs after the spec is locked. It prepares a git worktree, asks the worker to edit, verifies, and either retries, publishes, or escalates.
* **Pre-lock** (`deterministic_prelock_workflow`) runs before a human accepts the spec. It records impact, runs the red preflight, and runs the pre-critic. It stops before the dev graph.

Builders are `build_dev_workflow` and `build_prelock_workflow`. Runners are `execute_workflow_run` and `execute_prelock_workflow`.

## Define your workflow

A builder does three things:

1. Allocate a `RunScope` for this `run_id`.
2. Bind each node function to that scope. The bound callable's `__name__` is the node name.
3. Return `Workflow(name=..., edges=[...])`.

Dev edges:

```text
START → prepare_worktree_node → execute_worker_node → verify_python_node
verify_python_node --retry--> execute_worker_node
verify_python_node --passed--> publish_mr_node
verify_python_node --escalated--> escalate_node
```

Pre-lock edges:

```text
START → prelock_impact_node → prelock_preflight_node
prelock_preflight_node --passed--> prelock_critic_node
prelock_preflight_node --failed--> prelock_failed_node
```

A route is the string on the `Event` returned by the node (`_route` in `packages/adk-flow-workflow/src/adk_flow_workflow/nodes.py`). Google ADK follows the matching key in the edge dict. There is no fourth dev route and no third pre-lock route.

## Nodes

Node input for the first node is the session message. Later nodes receive the dict the previous node returned.

`prepare_worktree_node` reads `spec` from that message, creates or reuses the worktree, optionally runs the dependency sync and the TDD red preflight, and moves the run to `RUNNING` when the CAS from `SPEC_LOCKED`, `ESCALATED`, or `RUNNING` succeeds.

`execute_worker_node` calls `rt().get_worker_provider().run_worker`. A human hint on attempt 0 forces `REPAIRING`. Later attempts enter `REPAIRING` from `VERIFYING`, `REPAIRING`, `RUNNING`, or `ESCALATED`.

`verify_python_node` moves the run to `VERIFYING`, audits the worktree through `RunScope.pipeline`, runs lint and pytest (a missing binary is skipped; a missing pytest becomes `python -m pytest` unless `ADK_TEST_CMD` is `skip`, `none`, or `off`), and routes:

* `passed` when audit, tests, and the deterministic verdict guard agree
* `retry` when another repair attempt is allowed
* `escalated` on zero diff, a repeated error fingerprint, or the attempt cap

The AST veto overrides a critic approval. The critic cannot mark a run passed when `audit_ast_diff` reports a blocking finding.

`publish_mr_node` calls `flush_forge_outbox`. An offline forge moves `FORGE_PENDING`, `REVIEWING`, or `VERIFYING` to `MR_READY`. A failed push or merge request stays `FORGE_PENDING` with the same head. A second flush with the same head and merge-request URL is a no-op.

`escalate_node` applies `ESCALATED` from the escalate-from set, which includes `FORGE_PENDING`.

Pre-lock nodes write impact, red evidence, and the pre-critic report through the store's pre-lock helpers. Failure routes to `prelock_failed_node` and records `prelock_error`.

## State

`StateStore.apply` is the status writer. `_transition_or_update` uses it.

* The expected status list is the CAS precondition.
* `is_valid_transition` refuses a jump the matrix does not allow. The refused write does not copy a stale status back.
* Closed statuses are `ABORTED` and `MR_READY`. A writer that finds one of those stores non-status fields only when the helper allows it, and does not leave the closed status.
* A CAS miss means another writer won. The helper records fields that are not a status change and returns.

`retry_forge_delivery` runs only from `FORGE_PENDING`, and only when the stored verdict is approved.

## Run

`execute_workflow_run` requires `spec_json` on the run. It builds the dev workflow, creates a session id from the run id, the attempt, and whether a human hint is present, then iterates `runner.run_async`. `CancelledError` propagates. Any other exception emits `run.crash` and escalates.

`execute_prelock_workflow` clears `prelock_error`, runs the pre-lock workflow, and returns impact, red evidence, the pre-critic report, and `error` when one was stored.

Session app name is `adk_dev_flow`. User id is `developer`. Logging uses the logger `adk_dev_flow.workflow` and `rt().flow_logging.bind_run`.

## Host contract

Bind a module before calling a builder or a runner. The dev builder reads `pipeline` immediately. Everything else is read when the node or runner executes.

| Attribute | Used for |
|---|---|
| `pipeline` | `DevPipeline` class constructed for `RunScope.pipeline` |
| `run_subprocess_safe` | git, pytest, lint |
| `run_subprocess_sync` | synchronous preflight pytest |
| `no_window_kwargs` | Windows `subprocess` flags |
| `resolve_tool_command` | ruff and pytest argv; `None` skips lint |
| `sync_worktree_dependencies` | async dependency sync |
| `sync_worktree_dependencies_sync` | preflight dependency sync |
| `get_worker_provider` | worker implementation |
| `audit_ast_diff` | semantic diff veto |
| `SymbolVisitor` | symbol scan inside verify |
| `run_readonly_critic_review` | optional delivery critic |
| `CodeBuddyLlm` | critic model client |
| `flow_logging` | `bind_run` and `emit` |
| `make_adk_runner` | ADK `Runner` adapter |

`adk_dev_flow.workflow` is that module for this repository.
