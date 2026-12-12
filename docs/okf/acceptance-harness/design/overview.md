---
type: Note
title: "总览"
description: "产品定义、成功标准，以及两层边界。"
status: "draft"
date: "2026-12-12"
stale_after: "2027-03-12T00:00:00Z"
generated:
  by: "agent:grok"
  at: "2026-12-12T09:19:00Z"
sources:
  - resource: "https://arxiv.org/html/2612.02442"
    title: "Freehand: The Bitter Lesson Comes to Agent Harnesses"
    id: "freehand"
  - resource: "https://developers.redhat.com/articles/2026/11/12/agent-harness-engineering-separating-model-capabilities-enforcement"
    title: "Agent harness engineering: separating model capabilities from enforcement"
    id: "redhat"
---

# 总览

这个产品不是一个更会写代码的 Agent。写补丁的提议者可以换成任何模型或现成外壳。留下来的是一台验收机：给定一份冻结的契约和一个不受信任的提议者，它要么交出一份可重放的交付回执，要么给出一个可复现的停止原因。

别人不看对话，只靠回执就能复核「这次到底过没过」。

## 两层

| 层 | 谁来做 | 可以多厚 |
|---|---|---|
| 提议者 | 模型 | 前沿模型要薄：一个 shell、自己改的历史、一个计量器。弱模型才加步骤和窄工具。 |
| 判定与控制 | 代码 | 永远厚。契约、策略、判定器、预算、回执、凭据都不交给模型。 |

[Freehand](https://arxiv.org/html/2612.02442) 证明的是：在外部评分已经存在时，少替前沿模型做决定，解题更好、更便宜。外部评分就是本方案里的 [判定器](../components/oracle.md)。Freehand 可以当提议者，不能当这个产品本身。

## 成功标准

一次被接受的运行必须同时满足：

1. 契约哈希与开跑前一致。
2. 结果树上的改动没有越出契约允许的路径，也没有改验收标准。
3. 判定器在提议者碰不到的进程里重跑，退出码与回执一致。
4. 远端若已创建，其幂等键等于结果树哈希。推送失败不会让提议者重做。
5. 决定账可以单独重放上述四条。对话账可以丢掉。

## 不在本层决定的事

提议者内部怎么规划、读哪些文件、把超时设成多久，由模型决定。外壳只在工具真正执行前拒绝越权，并在预算或判定失败时停止。
