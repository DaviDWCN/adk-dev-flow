---
type: OpsGuide
title: adk-flow-mutation
status: active
date: '2026-12-03'
stage: package
---

# adk-flow-mutation

AST mutation gate used before a spec is locked. It depends on `adk-flow-sandbox` for the test subprocess, not on the workflow.

```python
from adk_flow_mutation import evaluate_test_against_mutants_sync

report = evaluate_test_against_mutants_sync(
    target_source=source,
    test_source=test_source,
    target_module_name="src/app.py",
)
```

The main package re-exports this module from `adk_dev_flow.mutation`.
