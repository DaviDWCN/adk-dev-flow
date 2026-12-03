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

`DevPipeline` satisfies `OrchestratorProtocol`. Pass `forge=` or `store=` to replace an implementation.
