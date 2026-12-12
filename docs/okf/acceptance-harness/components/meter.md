---
type: Note
title: "计量器"
description: "每轮之后更新花费、时间和上下文体积，并触发停止。"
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
---

# 计量器

计量器在控制面。每轮工具调用结束后追加一条 `meter_sample`。

## 记什么

| 字段 | 含义 |
|---|---|
| `usd` | 累计花费。 |
| `wall_seconds` | 从运行开始的墙钟时间。 |
| `turns` | 已完成的模型轮次。 |
| `context_tokens` | 本轮请求的上下文体积。 |
| `identical_failure_streak` | 与上一轮判定摘要相同的连续次数。 |

样本同时以一行文本返回给沙箱里的只读端点，供前沿模型自己决定要不要停。返回数字，不返回停止权。停止仍由控制面执行。

## 停止

任一字段达到契约里的 `budget`，控制面停止，不再执行下一条工具调用。原因使用 [停止条件](../operations/stops.md) 里的预算类原因。

相同失败的计数只看判定器摘要的哈希，不看模型怎么描述这次失败。
