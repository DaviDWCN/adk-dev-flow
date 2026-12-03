---
type: EngineeringRule
title: 'Learned Rule: fix(critic): forbid tool-call tags in Pre-Critic and readonly
  Critic system instructions'
status: active
source_run_id: ca89b39cab87
paths:
- src/adk_dev_flow/workflow.py
- src/adk_dev_flow/codebuddy_bridge.py
tags:
- learned
- auto-distilled
timestamp: '2026-12-03T16:05:22.805021+00:00'
---

# Learned Rule: fix(critic): forbid tool-call tags in Pre-Critic and readonly Critic system instructions

## Summary & Context
Forbid tool-call tags in Pre-Critic and readonly Critic system_instruction and emit tool_call_hallucination diagnostics in CodeBuddyLlm.generate_content_async.

## Resolution & Key Gotchas
- **Verdict Summary**: 物理跑测全绿，AST 静态语义契约与工作区防篡改审计通过
- **Resolved Failure Fingerprint**:
```
FAILED tests/test_issue_27_critic_tool_call_guard.py::test_pre_critic_and_readonly_critic_instructions_forbid_tool_calls
FAILED tests/test_issue_27_critic_tool_call_guard.py::test_codebuddy_llm_detects_tool_call_hallucination_and_logs[<\uff5cDSML\uff5c invoke name="Read"><parameter name="file_path">src/a.py</parameter></\uff5cDSML\uff5c>-True]
```
