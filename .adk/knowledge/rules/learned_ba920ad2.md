---
type: EngineeringRule
title: 'Learned Rule: chore(ci): configure explicit ruff lint baseline and add Windows
  CI test matrix'
status: active
source_run_id: ba920ad235c7
paths:
- ruff.toml
- .github/workflows/test.yml
tags:
- learned
- auto-distilled
timestamp: '2026-12-03T14:41:19.486834+00:00'
---

# Learned Rule: chore(ci): configure explicit ruff lint baseline and add Windows CI test matrix

## Summary & Context
新增根目录 ruff.toml 显式配置高信噪比基线规则，并在 .github/workflows/test.yml 中增加 ruff check 门禁与 windows-latest 核心测试矩阵。

## Resolution & Key Gotchas
- **Verdict Summary**: 物理跑测全绿，AST 静态语义契约与工作区防篡改审计通过
- **Resolved Failure Fingerprint**:
```
rktree_utils.py tests/test_issue_24_worktree_packages_pypath.py tests/test_issue_21_l…
   |                                                                  ^^^^^

invalid-syntax: Simple statements must be separated by newlines or semicolons
  --> .github\workflows\test.yml:58:222
   |
57 | …
58 | …rktree_utils.py tests/test_issue_24_worktree_packages_pypath.py tests/test_issue_21_lint_and_async_kill.py
   |                                                                  ^^^^^

Found 95 errors.
```
