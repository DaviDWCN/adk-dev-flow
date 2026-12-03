---
type: OpsGuide
title: adk-flow-sandbox
status: active
date: '2026-12-03'
stage: package
---

# adk-flow-sandbox

Physical sandbox for the adk-dev-flow pipeline: Git worktree audit, path allowlists, and subprocess helpers.

Usable on its own. No dependency on `adk-flow-core` or `adk-flow-graph`.

## Usage

```python
from pathlib import Path
from adk_flow_sandbox import SandboxManager, SandboxManagerProtocol, compute_file_sha256

mgr = SandboxManager(Path("/path/to/worktree"), repo_root=Path("/path/to/repo"))
ok, msg = mgr.sync_dependencies(["httpx>=0.27"])
digest = compute_file_sha256(Path("tests/test_app.py"))
```

`SandboxManager` resolves `worktree` and `repo_root` to absolute paths and satisfies `SandboxManagerProtocol`.

Module-level helpers (`audit_worktree_changes`, `evaluate_file_edit`, `run_subprocess_safe`) stay available for existing callers. The main package re-exports them from `adk_dev_flow.worktree_utils`, `adk_dev_flow.guard`, and `adk_dev_flow.subproc`.
