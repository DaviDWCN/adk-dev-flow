---
type: EngineeringRule
title: 'Learned Rule: fix(sandbox): include worktree packages/*/src in PYTHONPATH
  for monorepo isolation'
status: active
source_run_id: 8885bbc79f69
paths:
- packages/adk-flow-sandbox/src/adk_flow_sandbox/worktree_utils.py
- src/adk_dev_flow/codebuddy_bridge.py
tags:
- learned
- auto-distilled
timestamp: '2026-12-03T14:15:11.132560+00:00'
---

# Learned Rule: fix(sandbox): include worktree packages/*/src in PYTHONPATH for monorepo isolation

## Summary & Context
在 build_worktree_subproc_env 与 run_codebuddy_worker 中前置注入 worktree/packages/*/src 到 PYTHONPATH，修复 monorepo 子包在隔离 Worktree 中回退导入主仓旧源码的问题。

## Resolution & Key Gotchas
- **Verdict Summary**: 物理跑测全绿，AST 静态语义契约与工作区防篡改审计通过
- **Resolved Failure Fingerprint**:
```
      normalized.encode("utf-8"),
102 |         f"{normalized}\n".encode("utf-8"),
    |         ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
103 |     )
104 |     return any(compute_sha256_bytes(candidate) == expected_sha256 for candidate in candidates)
    |
help: Remove unnecessary `encoding` argument
    |
101 |         normalized.encode("utf-8"),
    -         f"{normalized}\n".encode("utf-8"),
102 +         f"{normalized}\n".encode(),
103 |     )
    |

Found 2 errors.
[*] 2 fixable with `--fix`.
```
