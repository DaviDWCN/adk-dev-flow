# adk-flow-graph

Code graph, impact analysis, and AST audit for the adk-dev-flow deterministic AI development workflow.

This package is designed to be usable **standalone** (e.g. via `adk-impact` CLI) and as a library by the orchestrator.

## Status

**Initial extraction (in progress)**

- `CodeGraphProtocol` is defined in `protocols.py`.
- Concrete implementation currently still lives in the main package (`src/adk_dev_flow/ast_graph.py`, `cpg.py`).
- This package will receive the migrated implementation in subsequent steps.
- No dependency on `adk-flow-core` (graph does not need StateStore or SpecContract).

## Planned public surface

```python
from adk_flow_graph import CodeGraphProtocol

# Concrete class (after migration):
# from adk_flow_graph import CodeGraph

def analyze(targets: list[str]) -> None:
    # graph: CodeGraphProtocol = CodeGraph(repo_root)
    # report = graph.analyze_impact(targets)
    ...
```

See `docs/graph-flow.md` for data boundaries and how the orchestrator combines this package with core.
