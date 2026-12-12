---
type: "Concept"
title: "门禁"
description: "独立进程跑验收测试。全绿才能继续，Agent 不能代替退出码。"
status: "draft"
stale_after: "2027-03-12T00:00:00Z"
generated:
  by: "agent:grok"
  at: "2026-12-12T10:50:00Z"
sources:
  - resource: "https://github.com/DaviDWCN/adk-dev-flow/blob/main/docs/okf/acceptance-harness/index.md"
    title: "先前的厚方案，仅作背景，不是本理论"
    id: "prior-harness"
---

# 门禁

门禁只有一条规则：设计所点名的验收测试，由一条不加载该 Agent 的进程执行，全部退出码为 0，才允许继续。

## 执行

- 命令是设计里的 `test_command`，按参数数组执行，不经过 Agent 的 shell。
- 工作树是 Agent 交出的实现。执行测试不应改写这棵树。若树被测试改写，结果无效。
- 执行前核对设计和验收测试的哈希。不一致则停止，原因是标尺被改过，而不是测试失败。

## 结果

| 结果 | 含义 | 能否继续 |
|---|---|---|
| 哈希不一致 | 设计或验收测试在冻结后变了 | 否 |
| 任一退出码非 0 | 实现没有做出测试所编码的行为 | 否 |
| 全部退出码为 0，且哈希一致，且树未被测试改写 | 实现通过了这份设计里已被测试编码的部分 | 是 |

继续的意思只是：可以进入下一步，例如合并或下一个任务。没有第三态，也没有「Agent 认为可以通过」。

失败就停在这一步。要不要改实现后再跑一次，是人决定的。再跑时仍然不能改设计和验收测试。
