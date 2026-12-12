---
type: Note
title: "回执"
description: "运行结束时由控制面签发的唯一对外结论。"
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

# 回执

回执在决定账关闭之后签发。提议者不能签发。

## 字段

| 字段 | 含义 |
|---|---|
| `receipt_id` | 稳定标识。 |
| `contract_hash` | 冻结时的哈希。 |
| `base_tree` | 基线。 |
| `result_tree` | 结束时的树。放弃且没有改动时等于基线。 |
| `decision` | `accept` 或 `stop`。 |
| `stop_reason` | `decision=stop` 时必填。取值见 [停止条件](../operations/stops.md)。 |
| `decision_ledger_hash` | 整条决定账的末端哈希。 |
| `oracle` | 最后一次判定的命令退出码。未跑过则为空，且不得为 `accept`。 |
| `meter` | 结束时的花费、时间、轮次。 |
| `proposer` | `profile`（`frontier` 或 `guided`）和 `model_id`。 |
| `notes` | 可选评注。不参与 `decision`。 |
| `signed_by` | 控制面密钥标识。 |

## 接受的充要条件

同时满足才可以为 `accept`：

- 契约哈希未变。
- 最后一条 `oracle_result` 全部退出码为 0，且判定没有改树。
- 没有未关闭的 `policy_violation` 或逃逸怀疑。
- 结果树相对基线的路径都在允许范围内，且不在禁止范围内。
- 预算没有在这条判定之前越界。若判定本身超预算，记停止，不记接受。

不满足时 `decision` 只能是 `stop`。没有第三态。
