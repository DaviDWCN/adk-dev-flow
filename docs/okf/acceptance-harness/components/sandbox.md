---
type: Note
title: "沙箱"
description: "提议者能摸到的全部世界。控制面不在其中。"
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

# 沙箱

沙箱是一次运行的执行边界，不是 git worktree 这个名字。worktree 只是挂进去的目录之一。

## 里面有什么

- 从 `base_tree` 检出的工作目录，可写。
- 契约允许的依赖缓存，若 `network_allow` 非空。
- 前沿配置下的历史文件。
- 一个只读的计量器端点，只返回数字，不返回凭据。

## 里面没有什么

- 远端令牌、签名钥、决定账文件、回执。
- 控制面的套接字，除了「提交工具调用」和「读计量器」这两个窄接口。
- 宿主家目录、其他运行的工作树。

## 网络

缺省拒绝。只有 `network_allow` 里的主机可以出去。判定器不走这条网络策略的例外。它在控制面，需要的权限由部署单独给，不进沙箱。

## 逃逸

文件策略挡不住所有逃逸。沙箱还要有操作系统或虚拟机一级的隔离。策略门是第二道，不是唯一一道。怀疑逃逸时停止原因为 `sandbox_escape_suspected`，不尝试在同一沙箱里继续。
