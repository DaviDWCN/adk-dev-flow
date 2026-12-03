---
type: ArchitectureDoc
title: 'Sandbox 模块数据流与边界说明'
status: active
component: sandbox
date: '2026-12-03'
code_refs:
  - packages/adk-flow-sandbox
  - src/adk_dev_flow/worktree_utils.py
  - src/adk_dev_flow/guard.py
  - src/adk_dev_flow/subproc.py
---

# Sandbox 模块数据流与边界说明

物理沙箱负责工兵改动的隔离与事后审计，不负责流程状态，也不负责代码图谱。

## 职责

| 能力 | 入口 | 说明 |
|------|------|------|
| 路径策略 | `is_protected_path` / `is_path_under` / `evaluate_file_edit` | 受保护路径与白名单 |
| 依赖隔离 | `sync_worktree_dependencies_sync` | 增量依赖只装进 worktree 内的 venv |
| 事后审计 | `audit_worktree_changes` | 哈希校验锁定测试，拒绝白名单外改动 |
| 进程执行 | `run_subprocess_safe` / `run_subprocess_sync` | 超时与进程树清理 |
| 门面 | `SandboxManager` | 满足 `SandboxManagerProtocol` |

## 与其他模块的边界

- 不依赖 `adk-flow-core`。调用方传入 `allowed_paths` 和锁定测试哈希，沙箱不读取 `StateStore`。
- 不依赖 `adk-flow-graph`。越权判断只看路径与 Git 状态，不做 AST 分析。
- 主包 `worktree_utils.py`、`guard.py`、`subproc.py` 是重新导出，现有导入路径保持不变。
