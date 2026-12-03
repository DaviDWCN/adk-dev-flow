---
type: ArchitectureDoc
title: 'Forge 模块数据流与边界说明'
status: active
component: forge
date: '2026-12-03'
code_refs:
  - packages/adk-flow-forge
  - src/adk_dev_flow/forge_client.py
  - src/adk_dev_flow/gitlab_client.py
---

# Forge 模块数据流与边界说明

Forge 只负责远端代码托管：读 Issue、开 MR/PR、评论、取消草稿。它不持有流程状态，也不碰本地 worktree。

## 职责

| 能力 | 入口 | 说明 |
|------|------|------|
| 选择实现 | `get_git_forge` | 环境变量优先，其次 remote URL，最后离线 `NullGitForge` |
| 契约 | `GitForgeProtocol` | issue 与 MR/PR 操作 |
| GitHub | `GitHubClient` | `httpx` 调 REST |
| GitLab | `GitLabClient` | 真正发请求时才 import `python-gitlab` |
| 离线 | `NullGitForge` | 不访问网络，供单测和本地流程使用 |

## 与其他模块的边界

- 不依赖 core、graph、sandbox。Windows 下隐藏控制台的参数在本包内自带，不引用 sandbox。
- 编排层传入 `repo_root` 和分支名。Forge 不读取 `StateStore`，也不执行路径审计。
- 主包 `forge_client.py` 与 `gitlab_client.py` 继续重新导出，现有导入不变。
