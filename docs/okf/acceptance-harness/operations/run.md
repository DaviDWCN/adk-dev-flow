---
type: Note
title: "一次运行"
description: "从冻结到回执的顺序。没有隐式分支。"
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

# 一次运行

1. 人提交目标与判定命令。控制面在基线上执行判定命令，记下红灯证据，规范化并哈希，冻结契约。决定账第一条是 `contract_frozen`。
2. 控制面按模型档位选择前沿或弱模型配置，创建沙箱，挂上不含凭据的工作目录。
3. 提议者发出工具调用。策略门先落账再执行。计量器在每轮之后落账。
4. 提议者宣布就绪，或主动放弃，或控制面因预算停止。
5. 若工作树相对基线没有差异：停止，原因 `empty_diff`。不调用判定器。
6. 否则把树复制到判定器的目录里执行契约命令。结果落账。
7. 通过则检查路径约束，签发 `accept` 回执。失败则把摘要交回提议者，相同失败计数加一。未触停止条件则回到第 3 步。
8. 任何停止都签发 `stop` 回执，原因来自 [停止条件](stops.md)。
9. 只有 `accept` 才进入 [远端投递](../components/delivery.md)。

人只出现在第 1 步，以及 `stop` 之后是否再开一份新契约。中间没有批准按钮能把失败改成接受。
