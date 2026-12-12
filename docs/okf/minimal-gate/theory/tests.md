---
type: "Concept"
title: "验收测试"
description: "测试从设计的行为导出，先于 Agent 写实现，并且不使用模型。"
status: "draft"
stale_after: "2027-03-12T00:00:00Z"
generated:
  by: "agent:grok"
  at: "2026-12-12T11:12:00Z"
sources:
  - resource: "https://github.com/DaviDWCN/adk-dev-flow/blob/main/docs/okf/acceptance-harness/index.md"
    title: "先前的厚方案，仅作背景，不是本理论"
    id: "prior-harness"
---

# 验收测试

验收测试是设计的可执行形式。它回答的是：Agent 开发出来的东西，有没有做出设计里点名的那些行为。

## 从设计来

每条测试声明自己覆盖哪些行为 `id`。设计里的每条行为至少被一条测试覆盖。没有测试覆盖的行为，保留在设计里，但不算被证明。

测试在这一轮的红之前写完。写测试的不是正在被这些测试裁判的那次实现。一条新测试在实现改动前必须失败，见 [TDD](tdd.md)。已经通过的旧测试不要求先失败。

## 不是模型

测试的判定是进程退出码和断言，不是一次模型调用。测试里不请模型回答「像不像做对了」。

测试失败时，可以留下断言消息和截断输出。这些是事实，不是分数。

## 实现碰不到

`acceptance_tests` 和设计文件都在 `frozen_paths` 里。Agent 改这些路径，这次实现直接无效，不再解释测试为什么变绿。

Agent 可以加不属于验收的其他测试，那些测试不参与这道门禁。
