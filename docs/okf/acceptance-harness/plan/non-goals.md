---
type: Note
title: "非目标"
description: "明确不做的事。以后若要做，先改这份概念，而不是直接做。"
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
  - resource: "https://arxiv.org/pdf/2610.14224"
    title: "Harness2: Recursive Agent Harnessing for an Open World"
    id: "harness2"
---

# 非目标

- 做一个比现成外壳更会写代码的 Agent，并把它当成产品主体。
- 用总控模型选择下一阶段。
- 把放行用的判定命令交给提议者当工具。
- 让评注模型覆盖非零退出码。
- 把学到的规则自动写入下一轮提示词。
- 用对话摘要恢复运行。
- 为前沿模型预设修复步骤、固定短超时，或用更多子 Agent 来提高分数。
- 把预算、身份和路径规则写进系统提示词就当作已经执行。

这些事里，有的是别人的产品已经做好的提议者。有的是文献里对前沿模型有害的预设。有的是模型犯错时会失效的控制。
