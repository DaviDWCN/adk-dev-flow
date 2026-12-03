---
type: EngineeringRule
title: 'Learned Rule: feat(workflow): support {paths} placeholder in ADK_LINT_CMD'
status: active
source_run_id: 8eae0a11d5e0
paths:
- src/adk_dev_flow/workflow.py
- README.md
tags:
- learned
- auto-distilled
timestamp: '2026-12-03T15:08:04.976940+00:00'
---

# Learned Rule: feat(workflow): support {paths} placeholder in ADK_LINT_CMD

## Summary & Context
在 verify_python_node 为 ADK_LINT_CMD 传入 placeholder_vars={'paths': ...} 以支持按 allowed_paths 缩窄自定义 lint 扫描范围，并同步更新 README.md 说明。

## Resolution & Key Gotchas
- **Verdict Summary**: 物理跑测全绿，AST 静态语义契约与工作区防篡改审计通过
- **Resolved Failure Fingerprint**:
```
FAILED tests/test_issue_25_lint_paths_placeholder.py::test_adk_lint_cmd_paths_placeholder_existing_spaced_and_unicode_paths
FAILED tests/test_issue_25_lint_paths_placeholder.py::test_adk_lint_cmd_empty_targets_without_placeholder_and_failure_route
```
