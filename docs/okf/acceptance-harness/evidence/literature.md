---
type: Note
title: "文献对照"
description: "上一版四层方案相对 2026 年文献的差距，以及本包如何改。"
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
  - resource: "https://developers.redhat.com/articles/2026/11/12/agent-harness-engineering-separating-model-capabilities-enforcement"
    title: "Agent harness engineering: separating model capabilities from enforcement"
    id: "redhat"
  - resource: "https://picrew.github.io/LLM-Harness/"
    title: "Agent Harness Engineering: A Survey (ETCLOVG)"
    id: "etclovg"
  - resource: "https://www.archcrux.com/articles/how-coding-agents-actually-work"
    title: "How Coding Agents Actually Work"
    id: "archcrux"
  - resource: "https://arxiv.org/pdf/2610.14224"
    title: "Harness2: Recursive Agent Harnessing for an Open World"
    id: "harness2"
---

# 文献对照

上一版只有四层：冻结契约、可替换提议者、碰不到的判定器、先落本地的回执。放行权的方向是对的。提议者被编排得太死，控制面也还没移出沙箱。

| 文献要求 | 上一版 | 本包 |
|---|---|---|
| 外部判定，模型不给自己打分 | 已采用 | 保留。评注模型必须与提议者分开，且不能读取提议者的自我评价作为分数。 |
| 前沿模型自己决定做法 | 未采用。步骤、工具、上下文都由外壳规定 | [提议者](../components/proposer.md) 的前沿配置只留 shell、自管历史和计量器。 |
| 预算是停止条件 | 只有轮次和相同失败 | [计量器](../components/meter.md) 增加花费、墙钟时间和上下文体积。 |
| 策略打在工具调用上 | 用「禁止 shell」代替策略 | shell 对前沿配置开放。拒绝的是越权写、改验收标准、携带凭据和契约外的出网。 |
| 账本和凭据在沙箱外 | 只要求判定器另起进程 | [沙箱](../components/sandbox.md) 明确凭据、回执和签名钥不挂进工作目录。 |
| 事实与对话分开 | 回执含补丁和退出码 | [双账本](../components/ledgers.md)。决定账可单独重放。 |
| 从检查点恢复 | 只有结束后的回执 | [检查点](../operations/checkpoints.md)。中断后从决定账和树恢复，不从摘要恢复。 |
| 外壳可进化且不改标尺 | 只禁止自动注回 | [学习回路](../components/learning.md) 用 Propose–Probe–Compose，且禁止改契约和判定命令。 |

Freehand 的数字是作者自己的运行：11 个设置平均高 5.1 分，单任务成本约低 45%（$3.89 对 $7.14）。弱模型上官方外壳反过来更高。本包不把这些数字当成自己的验收线，只借用这个分叉。
