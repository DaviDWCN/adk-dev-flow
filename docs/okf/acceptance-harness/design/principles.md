---
type: Note
title: "设计原则"
description: "文献约束写成可检验的原则。违反任何一条，方案就不算落地。"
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

# 设计原则

## 标尺先于模型

开跑前冻结契约：目标、允许路径、禁止路径、判定命令、基线树、预算。跑的过程中提议者、评注模型、学习回路都不能改这份契约。见 [契约](../components/contract.md)。

## 放行权不在模型手里

模型给自己打分会偏松。评注可以写在回执上，不能把失败的判定改成通过。判定命令只来自契约，在另一进程执行。见 [判定器](../components/oracle.md)。

## 前沿模型不套步骤笼子

对前沿模型，预设修复步骤、固定工具菜单和代为压缩的上下文是笼子。弱模型上，同一套预设仍然有用。所以提议者有两种配置，判定器只有一种。见 [提议者](../components/proposer.md)。

## 必须成立的性质放在模型外面

身份、隔离、预算、从检查点恢复、对工具调用而不是对意图做策略、事后可查询。这些在模型犯错、被注入或变强时仍然要成立。见 [策略门](../components/policy.md)、[计量器](../components/meter.md)、[检查点](../operations/checkpoints.md)。

## 控制面不进沙箱

回执、批准记录、判定器、远端凭据放在提议者读不到的地方。工作目录里只有仓库和这次允许的依赖。见 [沙箱](../components/sandbox.md)。

## 事实和对话分开

决定账是真相。对话账是可选附注，可以压缩或删除。恢复时读决定账和树，不读模型摘要。见 [双账本](../components/ledgers.md)。

## 外壳可以学，标尺不能学

学习回路用行为对比提出外壳修改。它不能改契约，也不能改判定命令。没有对照跑次的修改不得生效。见 [学习回路](../components/learning.md)。

## 一种失败配一种确定性检查

能写成规则的失败，不用第二个模型来判。评注模型只解释规则描述不了的失败。
