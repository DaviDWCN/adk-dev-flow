---
type: Note
title: "停止条件"
description: "回执里 stop_reason 的封闭集合。"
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

# 停止条件

`stop_reason` 只能是下面之一。未知值视为运行无效，不得当成接受。

| 原因 | 何时 |
|---|---|
| `oracle_pass` | 不用作停止。接受用 `decision=accept`。列在这里是为了禁止把它塞进 `stop_reason`。 |
| `budget_usd` | 累计花费达到上限。 |
| `budget_time` | 墙钟时间达到上限。 |
| `budget_turns` | 轮次达到上限。 |
| `budget_context` | 单轮上下文达到上限且模型拒绝自行缩小。 |
| `identical_failure` | 判定摘要哈希连续重复达到上限。 |
| `empty_diff` | 宣布就绪但树没有变化。 |
| `contract_tamper` | 契约哈希变化。 |
| `policy_violation` | 尝试写禁止路径、沙箱外路径或凭据。 |
| `sandbox_escape_suspected` | 隔离边界异常。 |
| `oracle_mutated_tree` | 判定命令改写了树。 |
| `proposer_abort` | 提议者主动放弃。 |
| `oracle_fail_exhausted` | 最后一次判定失败且不再允许新的轮次。 |

一次运行一个原因。若同时满足多条，取上表中更靠前、且属于预算或完整性的那条。完整性（篡改、越权、逃逸、判定改树）优先于预算。
