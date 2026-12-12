---
type: Note
title: "检查点"
description: "中断后从决定账和树恢复，不从对话摘要恢复。"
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
  - resource: "https://www.archcrux.com/articles/how-coding-agents-actually-work"
    title: "How Coding Agents Actually Work"
    id: "archcrux"
---

# 检查点

控制面在每次判定之后，以及每隔固定轮次，写一条 `checkpoint`：当前树哈希、决定账末端哈希、提议者配置标识。树对象必须已经在控制面的对象库里。

进程死掉之后：

- 找到最后一条 `checkpoint`。
- 若对象库里有该树，沙箱从这棵树重建。
- 决定账从末端继续追加，不改历史。
- 不调用模型来「回忆做到哪了」。

若对象库里没有这棵树，运行停止，原因按数据缺失处理，记入下一条 `stop`，原因使用 `contract_tamper` 只有在哈希对不上时才用。树丢失不是篡改。此时 `stop_reason` 允许扩展值 `checkpoint_missing`。该值也是封闭集合的一员。

对话历史能恢复则恢复，不能恢复就让前沿模型从树和最后一次判定摘要继续。弱模型配置由外壳重新给出短步骤和最后一次摘要。两种情况下都不重放已经执行过的工具副作用。
