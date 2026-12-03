---
type: ArchitectureDoc
title: 'Graph 模块数据流与边界说明'
status: active
component: graph
date: '2026-12-03'
code_refs:
  - packages/adk-flow-graph/src/adk_flow_graph/ast_graph.py
  - packages/adk-flow-graph/src/adk_flow_graph/cpg.py
  - packages/adk-flow-graph/src/adk_flow_graph/resource_graph.py
  - src/adk_dev_flow/ast_graph.py
  - packages/adk-flow-core
---

# Graph 模块数据流与边界说明

本文档梳理当前代码图谱（CodeGraph / CPG）在 adk-dev-flow 核心流程中的职责、数据边界，以及它与已独立的 `adk-flow-core` 之间的接口关系。实现已在 `packages/adk-flow-graph`；主包 `src/adk_dev_flow/ast_graph.py` 只做重新导出。

## 1. 模块职责概览

Graph 模块负责**静态代码理解与影响面推导**，不负责流程状态持久化（那是 core 的职责）。

| 能力 | 主要入口 | 输出 |
|------|----------|------|
| 增量索引（AST + CFG + DFG） | `CodeGraph.sync_git()` / `index_repo()` | 内存索引 + CAS 缓存（`.adk/cache/cpg_cache.db`） |
| 影响面分析（爆炸半径） | `CodeGraph.analyze_impact()` | `ImpactReport`（文件、调用方、测试、文档、资源、歧义符号） |
| 代码骨架生成 | `get_upstream_skeletons()` 及相关内部切片 | 保留签名/注解/Docstring 的 Type Stub |
| 静态硬审计 | `audit_ast_diff()` | `AstDiffReport`（破坏性变更、危险节点、DFG 污点） |
| 独立 CLI | `adk-dev-flow-impact` | 命令行查询任意仓库 |

## 2. 在核心流水线中的位置

```mermaid
flowchart LR
    subgraph PreLock["Pre-Lock 阶段"]
        A[flow_analyze_impact] --> B[CodeGraph.analyze_impact]
        B --> C[prelock_json.impact_analysis]
    end

    subgraph Worker["工兵执行阶段"]
        D[execute_worker_node] --> E[CodeGraph in worktree]
        E --> F[get_upstream_skeletons + 调用方签名]
        F --> G[Worker Prompt]
    end

    subgraph Publish["Step 8 硬门禁"]
        H[publish_mr_node] --> I[audit_ast_diff + symbol alignment]
        I --> J{approved?}
        J -->|否| K[ESCALATED]
        J -->|是| L[MR/PR]
    end

    C -.-> D
    Core[(adk-flow-core<br/>StateStore / SpecContract)] -.-> A
    Core -.-> H
```

### 2.1 Pre-Lock（影响面）

- 入口：`flow_analyze_impact`（`mcp_server.py`）
- 行为：实例化 `CodeGraph(root)`，调用 `analyze_impact`（支持 `include_working_tree` 与 `auto_narrow_from_git`）
- 结果：写入 `runs.prelock_json` 的 `impact_analysis` 字段，并可能推进状态到 `SPEC_DESIGNED`
- 与 core 的关系：只读/写入 StateStore 的 `prelock_json`，不直接依赖 SpecContract 的内部结构

### 2.2 工兵上下文注入

- 入口：`execute_worker_node`（`workflow.py`）
- 行为：在隔离 Worktree 内构建 `CodeGraph(worktree)`，调用 `get_upstream_skeletons(allowed_paths)` 生成骨架，并附带直接调用方签名
- 结果：注入 Worker Prompt，减少 Token 并降低接口幻觉
- 与 core 的关系：读取 SpecContract 的 `allowed_paths`（通过 StateStore 中的 `spec_json`），不修改状态

### 2.3 Step 8 硬门禁

- 入口：`publish_mr_node`
- 行为：对变更的 `.py` 文件执行 `audit_ast_diff`（公共 API 破坏性变更、语法错误、危险节点、函数级 DFG 污点），并做符号对齐
- 结果：存在 findings 时一票否决，直接 `ESCALATED`（不推送、不蒸馏）
- 与 core 的关系：读取运行状态与基线 SHA，不依赖 SpecContract 的具体字段 beyond 路径信息

## 3. 数据边界

### 3.1 Graph 自己拥有的数据

| 数据 | 存储位置 | 生命周期 | 说明 |
|------|----------|----------|------|
| FileAstInfo / FileCpg | 内存 + CAS SQLite | 进程内 + 缓存持久 | 按 Git Blob OID 缓存，schema_version 不一致时重建 |
| 反向文件依赖、符号表、调用反向边 | 内存 | 进程内 | `sync_git` / `index_repo` 后重建 |
| 文档-代码链接、资源依赖 | 内存 | 进程内 | 辅助影响面推导 |
| ImpactReport / AstDiffReport | 返回值 | 调用方持有 | 不持久化到 StateStore，除非调用方主动写入 prelock_json |

### 3.2 与 core 的边界

- **Graph 不依赖** `StateStore`、`SpecContract`、`RunStatus` 等 core 类型。
- **调用方**（orchestrator / mcp_server）负责：
  - 从 StateStore 读取 `allowed_paths` / `prelock_json`
  - 把 `ImpactReport` 序列化后写入 `prelock_json`
  - 决定何时调用 `analyze_impact` / `audit_ast_diff`
- Graph 只关心**代码本身**（文件内容、Git blob、符号、调用关系），不关心流程状态机。

### 3.3 已知边界（与现有文档一致）

- CFG 边目前主要做持久化，外部几乎不读取（详见 `docs/cpg-cas-architecture.md`）。
- 裸名重名时在 `ImpactReport.ambiguous_symbols` 中标记，调用方需用 `module:symbol` 或 `path:symbol` 收窄。
- 精度以文件级为主；符号级依赖 Diff Hunk 窄化或限定查询。

## 4. 建议的对外接口契约（为独立包准备）

以下 Protocol 是后续提取 `adk-flow-graph` 时的稳定表面。当前实现已基本满足，提取时只需正式声明。

```python
from typing import Protocol, runtime_checkable
from dataclasses import dataclass

@dataclass
class ImpactReport: ...
@dataclass
class AstDiffReport: ...

@runtime_checkable
class CodeGraphProtocol(Protocol):
    def analyze_impact(
        self,
        targets: list[str],
        *,
        changed_lines: dict[str, list[tuple[int, int]]] | None = None,
        auto_narrow_from_git: bool = False,
    ) -> ImpactReport: ...

    def get_upstream_skeletons(
        self, paths_or_symbols: list[str]
    ) -> dict[str, str]: ...

    def sync_git(self, commit_sha: str | None = None) -> dict[str, int]: ...

    def close(self) -> None: ...


def audit_ast_diff(
    base_code: str,
    new_code: str,
    file_path: str = "",
    allowed_dangerous_calls: set[str] | None = None,
) -> AstDiffReport: ...
```

### 4.1 与 core 的协作方式

- Orchestrator 持有 `StateStore`（core）和 `CodeGraph`（graph）。
- 读取 `spec.allowed_paths` → 调用 `graph.analyze_impact` → 把结果写入 `store.merge_prelock_data`。
- Worker 阶段读取 `allowed_paths` → 在 Worktree 上调用 `get_upstream_skeletons`。
- 发布阶段调用纯函数 `audit_ast_diff`，不需要完整 CodeGraph 实例。

这种设计保证：
- graph 包可以独立安装、独立运行（`adk-impact` CLI）
- core 包不引入 AST/CPG 依赖
- 两者通过调用方（orchestrator）组合，无循环依赖

## 5. 提取状态

1. `packages/adk-flow-graph/` 已承接 `CodeGraph`、`audit_ast_diff`、CPG 与资源图。
2. `CodeGraphProtocol` 在该包的 `protocols.py`。
3. 主包通过重新导出保持兼容。
4. 独立 CLI 入口保持 `adk-dev-flow-impact` 可用。

## 6. 参考

- 实现：`packages/adk-flow-graph/src/adk_flow_graph/ast_graph.py`、`cpg.py`、`resource_graph.py`
- 兼容入口：`src/adk_dev_flow/ast_graph.py`、`src/adk_dev_flow/cpg.py`
- CAS 架构细节：`docs/cpg-cas-architecture.md`
- 核心数据流：`docs/core-data-flow.md`
- 模块化进度：`docs/modularization-progress.md`
