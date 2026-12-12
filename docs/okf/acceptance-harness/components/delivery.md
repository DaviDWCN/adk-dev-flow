---
type: Note
title: "远端投递"
description: "接受之后的副作用。失败不重跑提议者。"
status: "draft"
date: "2026-12-12"
stale_after: "2027-03-12T00:00:00Z"
generated:
  by: "agent:grok"
  at: "2026-12-12T09:19:00Z"
sources:
  - resource: "https://www.archcrux.com/articles/how-coding-agents-actually-work"
    title: "How Coding Agents Actually Work"
    id: "archcrux"
---

# 远端投递

投递只在回执 `decision=accept` 之后发生。凭据只在控制面。

## 幂等

幂等键是 `result_tree`。同一棵树重复投递不得开出第二个远端记录。已存在则返回原来的地址，并在决定账追加 `delivery`，不改变回执的 `decision`。

## 失败

推送或开单失败：回执仍是 `accept`，投递状态为 `pending`。恢复时只重试投递。不重新启动提议者，不重新判定，除非结果树已经不在本地。

## 顺序

先有本地回执和结果树，后有远端。远端成功不是「代码第一次变正确」的定义。正确的定义是回执为 `accept`。
