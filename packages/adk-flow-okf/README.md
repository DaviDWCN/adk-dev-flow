# adk-flow-okf

Repository-level checks for OKF markdown: schema, cross-references, and optional code-reference checks.

This package does not own run state. `SpecContract` in `adk-flow-core` remains the producer of DevSpec files. Code-reference checks import `adk-flow-graph` when `validate_repo(..., check_code=True)` needs a graph (`pip install adk-flow-okf[graph]`).

```python
from adk_flow_okf import split_frontmatter, validate_repo
```

`python -m adk_dev_flow.okf` still works. The implementation lives here.
