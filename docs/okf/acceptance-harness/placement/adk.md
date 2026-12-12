---
type: Note
title: "ADK 放置"
description: "Google ADK 只充当提议者运行时。它不是验收机。"
status: "draft"
date: "2026-12-12"
stale_after: "2027-03-12T00:00:00Z"
generated:
  by: "agent:grok"
  at: "2026-12-12T09:19:00Z"
sources:
  - resource: "https://github.com/open-knowledge-format/open-knowledge-format/blob/main/SPEC.md"
    title: "Open Knowledge Format v0.3"
    id: "okf-0.3"
---

# ADK 放置

ADK 适合放在提议者这一侧。判定、账本和投递不迁进 Session。

| 本方案的部分 | 若用 ADK | 不要用 ADK 做的事 |
|---|---|---|
| 前沿或弱模型循环 | `Agent` 加工具。前沿配置等价于一个 bash 工具。 | 让 Agent 选择是否接受。 |
| 工具执行前拒绝 | `before_tool_callback` 或沙箱外的门。回调只做拒绝，不做编排。 | 在回调里改判定结果。 |
| 一次轮次的事件 | Runner 的 Session，可当作对话账。 | 把 Session 当成决定账。Session 没有契约哈希链。 |
| 图 | 可以没有图。若有，只表达控制面步骤：冻结、判定、签发、投递。 | 用 Agent 决定下一阶段。 |
| 节点异常重试 | `RetryConfig` 只重试控制面自己的瞬时错误。 | 用它代替判定失败后的下一轮。那一轮是新的提议，不是同一个节点的退避。 |
| 评注 | 可选的无工具 Agent，`output_schema` 固定。 | 把输出写进 `decision`。 |

控制面可以用任何语言实现。ADK 不在进程里时，前沿提议者也可以是外部外壳，只要它只拿沙箱和那三个信号。换掉 ADK 不换契约和回执。
