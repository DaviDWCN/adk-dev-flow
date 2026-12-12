---
type: Note
title: "判定器"
description: "唯一的放行依据。提议者碰不到这个进程。"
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
---

# 判定器

判定器从契约读取 `oracle_commands`，在一份工作树快照上执行。快照与提议者正在写的目录不是同一个目录。可以是克隆，也可以是只读挂载加拷贝。

## 规则

- 命令是参数数组，由控制面直接 exec，不经过提议者的 shell。
- 工作目录是 `oracle_cwd`。环境变量是一份固定白名单，不含远端令牌。
- 判定器不得改树。执行后树哈希若变化，回执为无效，原因是 `oracle_mutated_tree`。
- 全部命令退出码为 0 才是通过。通过写入决定账的 `oracle_result`，然后控制面才可以签发接受回执。
- 失败时，把退出码和截断输出摘要交回提议者。摘要有长度上限。原始日志留在控制面，不整段塞进上下文。

## 和评注的关系

评注模型可以在失败后读同一份摘要，写出解释。解释不改变 `oracle_result`。没有「评注通过，判定失败，仍然接受」这条路径。

## 重放

给定 `result_tree` 和 `contract_hash`，第三人重新执行命令，应得到回执里的退出码。这是评测里的必过项，见 [评测](../evaluation/criteria.md)。
