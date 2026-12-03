---
type: ArchitectureDoc
title: 'Orchestrator 组装边界说明'
status: active
component: orchestrator
date: '2026-12-03'
code_refs:
  - packages/adk-flow-orchestrator
  - src/adk_dev_flow/pipeline.py
  - src/adk_dev_flow/workflow.py
---

# Orchestrator 组装边界说明

编排层只串联四个已经独立的包，不重新实现它们的规则。

| 步骤 | 调用 | 所属包 |
|------|------|--------|
| 建 run、锁 spec | `DevPipeline.open_run` / `lock_spec` | core |
| 影响面 | `DevPipeline.analyze` | graph |
| 工兵改动审计 | `DevPipeline.audit_worktree` | sandbox |
| Issue / MR | `DevPipeline.forge` | forge |

`DevPipeline` 满足 `OrchestratorProtocol`。默认 forge 是离线的 `NullGitForge`；要按 remote 自动选择时传 `detect_forge=True`。替换审计实现用 `sandbox_factory`。`close()` 只释放本对象创建的 graph。换一个分析根目录时使用短生命周期的 `CodeGraph`，不替换流水线自己的 graph。`analyze(..., sync_working_tree=True)` 会先同步未提交文件。`lock_spec(..., enforce_matrix=True, expected_statuses=...)` 走与生产相同的 CAS 写入；不传这两个参数时仍是 `attach_spec(..., lock=True)`。

主路径已经把 `flow_init`、`flow_lock_spec` 的状态写入、影响面，以及八步流程里的 worktree 审计接到 `DevPipeline`。骨架提取仍直接使用 `CodeGraph`。

`src/adk_dev_flow/workflow.py` 里的 `build_dev_workflow` 仍是完整的八步 ADK 流程，还依赖 Google ADK、CodeBuddy 和变异测试。它没有搬进这个包，避免编排包反过来依赖主包。主包通过 `adk_dev_flow.pipeline` 重新导出 `DevPipeline`。
