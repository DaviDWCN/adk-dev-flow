---
type: "Concept"
title: "设计"
description: "OKF 钉住要被测试的行为，本身不是测试，也不证明实现。"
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

# 设计

一份设计是一个 OKF 概念。它在实现开始之前冻结。冻结之后，实现阶段谁都不能改它，包括写代码的 Agent。

## 必须写明的行为

设计要列出对外可观察的行为：给定什么输入或动作，必须观察到什么结果。一句不能被观察所核对的话，不算行为。

每条行为在设计里有稳定的标识，供验收测试点名。测试不点名的句子，不进入后面的证明。

## 必须写明的边界

| 字段 | 含义 |
|---|---|
| `behaviors` | 可观察行为的列表。每项有 `id` 和 `statement`。 |
| `acceptance_tests` | 覆盖这些行为的测试路径。 |
| `test_command` | 执行这些测试的参数数组，不是一段自然语言，也不是交给模型的句子。 |
| `allowed_paths` | 实现可以修改的路径。 |
| `frozen_paths` | 实现不可以修改的路径。至少包含这份设计自己和 `acceptance_tests`。 |

`test_command` 由门禁执行。Agent 看不到也可以。它只需要在失败时看到退出码和截断后的输出。

## 冻结

冻结按轮进行，不在整个设计写完时一次冻死所有测试。每一轮在看见红时冻结这一轮的设计和验收测试哈希。此后到这一轮的绿和重构结束，这些文件有任何一个字节变化，红记录作废，即使测试为绿。下一轮可以新增下一条行为的测试，那是新的冻结，不是修改上一轮已经冻结的断言。
