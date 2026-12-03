---
type: OpsGuide
title: adk-flow-orchestrator
status: active
date: '2026-12-03'
stage: package
---

# adk-flow-orchestrator

Composes the four independent packages. It does not reimplement them.

| Dependency | Role |
|---|---|
| `adk-flow-core` | run state and spec lock |
| `adk-flow-graph` | impact analysis |
| `adk-flow-sandbox` | worktree audit |
| `adk-flow-forge` | issue and merge request |

The Google ADK workflow in the main package (`build_dev_workflow`) is still the full eight-step runner. This package is the seam those steps call: open a run, lock a spec, analyze impact, audit the worktree.

```python
from adk_flow_orchestrator import offline_pipeline

pipe = offline_pipeline("/path/to/repo")
pipe.open_run("run-1", issue_iid=3)
report = pipe.analyze(["src/app.py"])
pipe.close()
```

`DevPipeline` satisfies `OrchestratorProtocol`. By default the forge is `NullGitForge`, so a subdirectory does not pick up a parent git remote. Pass `forge=` or `detect_forge=True` to talk to GitHub or GitLab. Pass `sandbox_factory=` to replace the worktree audit. An injected graph is left open; `close()` only releases a graph this pipeline created. Use it as a context manager.
