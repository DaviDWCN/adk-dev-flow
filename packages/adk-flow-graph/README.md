---
type: OpsGuide
title: adk-flow-graph
status: active
date: '2026-12-03'
stage: package
---

# adk-flow-graph

Code graph, impact analysis, and AST audit for the adk-dev-flow deterministic AI development workflow.

This package can be used **standalone** or composed by the orchestrator.

## Status

**Implementation migrated**

- `CodeGraph`, `ImpactReport`, `AstDiffReport`, `audit_ast_diff`, and supporting CPG / resource graph code now live in this package.
- `CodeGraphProtocol` is defined and satisfied by `CodeGraph`.
- Main package re-exports these symbols for backward compatibility.
- No hard dependency on `adk-flow-core`.

## Usage

```python
from pathlib import Path
from adk_flow_graph import CodeGraph, audit_ast_diff, CodeGraphProtocol

# Impact analysis
g = CodeGraph(Path("/path/to/repo"))
report = g.analyze_impact(["src/foo.py"])
print(report.impacted_production_files)
g.close()

# Pure AST audit
diff = audit_ast_diff(base_code, new_code, "src/foo.py")
if diff.has_issues:
    print(diff.dangerous_nodes, diff.breaking_issues)
```

## Protocol

```python
from adk_flow_graph import CodeGraphProtocol

def use_graph(graph: CodeGraphProtocol) -> None:
    report = graph.analyze_impact(["src/"])
    skeletons = graph.get_upstream_skeletons(["src/foo.py"])
```

## Optional dependencies

- **OKF document indexing**: `CodeGraph.index_docs` tries to import helpers from `adk_dev_flow.okf` when available.  
  If the main package is not installed, a minimal built-in fallback is used (frontmatter + `code_refs` only).  
  Full document-code linkage is available when `adk-dev-flow` is present.
