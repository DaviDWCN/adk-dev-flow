---
type: Note
title: "策略门"
description: "每一条工具调用在执行前由代码判定。模型的意图不作数。"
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

# 策略门

策略门在控制面。提议者提交调用，门先写一条决定，再决定是否执行。拒绝也要落账。

## 输入

工具名、参数、当前树哈希、契约哈希、剩余预算。不读模型的思考文本。

## 规则

按顺序，命中即停。

1. 预算已尽：拒绝，停止原因为对应的预算原因。
2. 写入路径命中 `forbidden_paths`，或未命中 `allowed_paths`：拒绝。
3. 参数里出现凭据路径、环境里的令牌名、或指向沙箱外的路径：拒绝，并记 `policy_violation`。
4. 网络目标不在 `network_allow`：拒绝。
5. 调用试图修改契约文件或决定账：拒绝。
6. 其余调用：允许。前沿配置下的 `bash` 也走这六条，不因工具名单独放行或封死。

弱模型配置没有 `bash`。这是工具菜单的差别，不是另一套放行逻辑。

## 输出

每条调用在决定账里是一条 `policy_decision`：`allow` 或 `deny`、规则编号、参数摘要的哈希。完整参数若含敏感片段，只留哈希。

同一调用不得执行两次。重试必须是新的序号。
