---
type: Note
title: "双账本"
description: "决定账是可重放的真相。对话账可以丢。"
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

# 双账本

## 决定账

追加写入，在沙箱外。每条记录：

| 字段 | 含义 |
|---|---|
| `seq` | 从 1 递增。 |
| `prev_hash` | 上一条的哈希。第一条指向契约哈希。 |
| `at` | RFC 3339。 |
| `kind` | `contract_frozen`、`policy_decision`、`tool_digest`、`meter_sample`、`oracle_result`、`checkpoint`、`stop`。 |
| `payload` | 结构化字段，见各组件。不含模型原文。 |

`tool_digest` 只含工具名、允许或拒绝、参数哈希、结果哈希和退出码。不含完整补丁文本。补丁由结果树表达。

决定账的哈希算法与契约相同。链断了，运行无效。

## 对话账

沙箱内的历史，加上控制面可选的归档。前沿配置下模型可以删改自己的历史。归档若与沙箱内历史不一致，以决定账为准，不以对话为准。

评注文本若保留，放在对话账或回执的 `notes`。`notes` 不参与接受与否。

## 恢复时读什么

读决定账里最后一条 `checkpoint` 或 `stop`，加上对应的树。不读对话摘要来猜测当时允许了什么。见 [检查点](../operations/checkpoints.md)。
