---
type: Note
title: "分期"
description: "先证明回执能重放，再接模型。"
status: "draft"
date: "2026-12-12"
stale_after: "2027-03-12T00:00:00Z"
generated:
  by: "agent:grok"
  at: "2026-12-12T09:19:00Z"
sources:
  - resource: "https://developers.redhat.com/articles/2026/11/12/agent-harness-engineering-separating-model-capabilities-enforcement"
    title: "Agent harness engineering: separating model capabilities from enforcement"
    id: "redhat"
---

# 分期

每一期的出口都是 [评测](../evaluation/criteria.md) 里若干必过项，不是「能跑完一个例子」。

## P0 验收机，没有模型

提议者是一个人，或一个把补丁应用到树上的程序。做完契约、策略门、判定器、决定账、回执。

出口：重放、越权、翻案（此时没有评注，用伪造的通过标志）、空转。投递可以还没有。

## P1 前沿提议者

接上一个 shell 型提议者、计量器和沙箱隔离。凭据留在外面。

出口：P0 全部保留，加上凭据、预算停止、恢复。

## P2 弱模型配置

同一判定器，换工具菜单和短步骤。用一份弱模型对照前沿配置，只为确认分叉值得存在，不为了把弱模型做成默认。

出口：两种配置的必过项都绿。报告分开。

## P3 远端投递

幂等键是结果树。失败保持 `accept` 且投递为 `pending`。

出口：投递那一行必过。

## P4 学习回路

离线提案。默认外壳在有 `human:` 的 `verified` 之前不变。

出口：一次被拒绝的提案确实没有进入默认配置。一次被接受的提案没有改动任何契约字段。
