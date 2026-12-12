---
type: Note
title: "架构"
description: "控制面与沙箱的边界，以及一次运行里谁有写权限。"
status: "draft"
date: "2026-12-12"
stale_after: "2027-03-12T00:00:00Z"
generated:
  by: "agent:grok"
  at: "2026-12-12T09:19:00Z"
sources:
  - resource: "https://www.archcrux.com/articles/how-coding-agents-actually-work"
    title: "How Coding Agents Actually Work"
    id: "archcrux"
  - resource: "https://developers.redhat.com/articles/2026/11/12/agent-harness-engineering-separating-model-capabilities-enforcement"
    title: "Agent harness engineering: separating model capabilities from enforcement"
    id: "redhat"
---

# 架构

```
人 ──冻结──► 契约（只读，直到下次人工修订）
                 │
控制面（沙箱外，持有凭据与签名钥）
  策略门 ──允许或拒绝──► 决定账
  计量器 ──花费、时间、上下文体积──► 决定账
  判定器 ──退出码、树哈希──► 决定账
  回执 ◄── 决定账 + 结果树
  投递 ──仅当回执为接受，幂等键 = 结果树
                 │ 工具调用（无凭据）
沙箱
  工作目录
  提议者
    前沿：shell + 自管历史 + 读计量器
    弱模型：读、写、改 + 短步骤
  对话账（可丢）
```

学习回路不在这张图里。它在运行结束后离线读取脱敏的决定账，产出外壳提案，不参与当次放行。

## 写权限

| 对象 | 提议者 | 判定器 | 控制面 | 人 |
|---|---|---|---|---|
| 契约 | 否 | 否 | 否 | 冻结前可以 |
| 工作树里允许的路径 | 是 | 否 | 否 | 停止后可以 |
| 验收标准与禁止路径 | 否 | 否 | 否 | 冻结前可以 |
| 决定账 | 否 | 只追加判定结果 | 追加 | 否 |
| 对话账 | 前沿配置下可以编辑自己的历史 | 否 | 可归档 | 否 |
| 远端仓库 | 否 | 否 | 仅接受之后 | 否 |
| 外壳配置 | 否 | 否 | 仅学习回路批准后 | 是 |

判定器只读结果树的快照。若判定命令本身改写了树，这次运行无效，回执不得为接受。
