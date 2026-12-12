---
type: Note
title: "契约"
description: "开跑前冻结的唯一标尺。运行中不可变。"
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

# 契约

契约是一份规范化 JSON。冻结时计算 `contract_hash`，写入 [决定账](ledgers.md)。此后任何字节变化都使运行无效。

## 字段

| 字段 | 含义 |
|---|---|
| `contract_id` | 稳定标识。 |
| `actor` | 冻结这份契约的人，形如 `human:<id>`。 |
| `base_tree` | 基线 git 树或提交。判定器从这里开始。 |
| `goal` | 给人看的目标说明。不是判定命令。 |
| `allowed_paths` | 允许写入的路径前缀。 |
| `forbidden_paths` | 验收标准与其他不可改路径。优先级高于允许路径。 |
| `oracle_commands` | 参数数组的列表，不是交给 shell 的字符串。 |
| `oracle_cwd` | 相对工作树的目录。 |
| `budget` | `max_usd`、`max_wall_seconds`、`max_turns`、`max_identical_failures`、`max_context_tokens`。 |
| `network_allow` | 主机名列表。缺省为空，即不出网。 |
| `frozen_at` | RFC 3339 时间。 |

`goal` 可以写进提示词。`oracle_commands` 不能。提议者看不到判定命令的文本也可以，只需要在失败后看到退出码和截断后的输出摘要。

## 冻结规则

- 人在冻结前修订。冻结动作由控制面完成，并记下 `actor`。
- 冻结时，每条判定命令先在 `base_tree` 上跑一次。验收型任务要求这次是失败。失败证据的哈希写入契约，作为「红灯已被观察到」的事实。若契约声明不需要红灯，该字段为空，并在回执里标明。
- 学习回路、评注模型、提议者都没有写入接口。

## 规范化

哈希前：键排序、UTF-8、无多余空白、路径用 `/` 且不带前导 `./`。哈希是 SHA-256。
