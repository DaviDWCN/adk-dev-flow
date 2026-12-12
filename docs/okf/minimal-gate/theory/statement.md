---
type: "Theory"
title: "理论"
description: "正确性只等于实现通过了针对设计的验收测试。"
status: "draft"
stale_after: "2027-03-12T00:00:00Z"
generated:
  by: "agent:grok"
  at: "2026-12-12T11:12:00Z"
sources:
  - resource: "https://github.com/DaviDWCN/adk-dev-flow/blob/main/docs/okf/acceptance-harness/index.md"
    title: "先前的厚方案，仅作背景，不是本理论"
    id: "prior-harness"
---

# 理论

OKF 负责把设计钉死。针对这份设计写成的验收测试，才是裁判。Agent 写的代码，只有跑过这些测试，才算它做对了。

主路径只留三样：

| 东西 | 作用 |
|---|---|
| OKF 设计 | 写出对外可观察的行为，并在实现开始前冻结。 |
| 验收测试 | 把这些行为写成不调用模型的自动测试。先于实现，冻结后不可改。 |
| 门禁 | 另一条进程执行测试。全部退出码为 0 才允许继续。 |

Agent 是实现者。它不证明自己正确，也不能决定能不能继续。完成一条行为的方式是 [TDD](tdd.md)：先看见这条测试失败，再改实现到通过，通过之后才可以重构。一次只做一条行为。

先前那份更厚的验收机方案只作背景。本包没有采纳其中的评注模型、学习回路、双档提议者和由模型选择下一阶段。
