---
type: Note
title: "验收型 Agent Harness"
description: "一份与具体仓库实现无关的设计。产品是验收机：冻结契约、可替换提议者、沙箱外的判定与回执。本包按 OKF v0.3 书写。"
status: draft
date: "2026-12-12"
okf_version: "0.3"
license: "CC-BY-4.0"
generated:
  by: "agent:grok"
  at: "2026-12-12T09:19:00Z"
sources:
  - resource: "https://github.com/open-knowledge-format/open-knowledge-format/blob/main/SPEC.md"
    title: "Open Knowledge Format v0.3"
    id: "okf-0.3"
---

# 验收型 Agent Harness

本包是设计，不是实现说明。信任级别为未核验：只有 `generated`，没有 `verified`。

先读 [总览](design/overview.md)，再读 [原则](design/principles.md) 和 [架构](design/architecture.md)。组件从 [契约](components/contract.md) 读到 [学习回路](components/learning.md)。落地顺序在 [分期](plan/phases.md)。

## 概念

- [总览](design/overview.md)
- [原则](design/principles.md)
- [架构](design/architecture.md)
- [文献对照](evidence/literature.md)
- [契约](components/contract.md)
- [提议者](components/proposer.md)
- [沙箱](components/sandbox.md)
- [策略门](components/policy.md)
- [判定器](components/oracle.md)
- [计量器](components/meter.md)
- [双账本](components/ledgers.md)
- [回执](components/receipt.md)
- [远端投递](components/delivery.md)
- [学习回路](components/learning.md)
- [一次运行](operations/run.md)
- [停止条件](operations/stops.md)
- [检查点](operations/checkpoints.md)
- [ADK 放置](placement/adk.md)
- [评测](evaluation/criteria.md)
- [分期](plan/phases.md)
- [非目标](plan/non-goals.md)
