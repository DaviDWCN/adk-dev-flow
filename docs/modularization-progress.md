---
type: ArchitectureDoc
title: '模块化拆分进度'
status: active
component: modularization
date: '2026-12-03'
code_refs:
  - packages/adk-flow-core
  - packages/adk-flow-graph
  - packages/adk-flow-sandbox
  - packages/adk-flow-forge
  - packages/adk-flow-orchestrator
  - packages/adk-flow-mutation
  - packages/adk-flow-okf
  - src/adk_dev_flow/__init__.py
---

# 模块化拆分进度

## 已完成

### adk-flow-orchestrator (packages/adk-flow-orchestrator)

**接口契约**（`protocols.py`）：
- `OrchestratorProtocol`：`open_run` / `lock_spec` / `analyze` / `audit_worktree` / `close`

**内容**：
- `DevPipeline` 组装 core、graph、sandbox、forge，不重写它们的规则。
- `offline_pipeline` 固定使用 `NullGitForge`。
- 不依赖 Google ADK。完整八步流程仍在主包 `workflow.py`。
- 主包 `pipeline.py` 重新导出。
- 数据边界见 `docs/orchestrator-flow.md`。
- **小优化（2026-12-03）**：默认 forge 为 `NullGitForge`，避免子目录继承父仓库 remote；可注入 `sandbox_factory`；`close()` 不关闭外部传入的 graph；支持上下文管理器。

- **接入主路径（2026-12-03）**：`flow_init` 走 `open_run`；`flow_lock_spec` 在原有门禁之后走 `lock_spec`；影响面和 worktree 审计走 `DevPipeline`。骨架提取仍直接用 `CodeGraph`。八步 ADK runner 仍在主包。

### adk-flow-mutation / adk-flow-okf

- `mutation` 只依赖 sandbox。主包 `mutation.py` 重新导出。
- `okf` 依赖 core 和 sandbox，代码对照检查可选依赖 graph。不并进 core。主包 `okf.py` 重新导出，`python -m adk_dev_flow.okf` 仍可用。

### adk-flow-forge (packages/adk-flow-forge)

**接口契约**（`protocols.py`）：
- `GitForgeProtocol`：`platform_name` / `enabled` / `get_issue` / `create_issue` / `create_or_update_mr` / `post_mr_note` / `mark_mr_ready`

**内容**：
- `GitHubClient`、`GitLabClient`、`NullGitForge`、`get_git_forge` 已迁入本包。
- 主包 `forge_client.py` 改为重新导出；`gitlab_client.py` 仍从主包转发。
- 不依赖 core / graph / sandbox。GitHub 依赖 `httpx`；GitLab 的 `python-gitlab` 为可选 extra。
- 基础测试覆盖标题前缀、remote 解析、Null forge 与工厂的离线开关。
- 数据边界见 `docs/forge-flow.md`。

### adk-flow-sandbox (packages/adk-flow-sandbox)

**接口契约**（`protocols.py`）：
- `SandboxManagerProtocol`：`audit_changes` / `sanitize` / `sync_dependencies`

**内容**：
- `worktree_utils`、`guard`、`subproc` 已迁入本包。
- `SandboxManager` 是对审计、清理、依赖同步的薄门面。
- 主包三个模块改为重新导出。
- 无对 core / graph 的依赖。
- 基础测试覆盖路径策略、依赖规格拒绝、哈希稳定、白名单内外审计、锁定测试被篡改后恢复。
- **小优化（2026-12-03）**：`SandboxManager` 将 worktree / repo_root 解析为绝对路径。
- 数据边界见 `docs/sandbox-flow.md`。

### adk-flow-graph (packages/adk-flow-graph) — 实现已迁移

**接口契约**（`protocols.py`）：
- `CodeGraphProtocol`：`analyze_impact` / `get_upstream_skeletons` / `sync_git` / `close`（返回类型为 `ImpactReport`）
- `audit_ast_diff` 已有真实实现

**当前状态**：
- `CodeGraph`、`ImpactReport`、`AstDiffReport`、`audit_ast_diff`、CPG、resource graph 已迁入本包。
- 主包 `src/adk_dev_flow/ast_graph.py`、`cpg.py`、`resource_graph.py` 改为薄重新导出。
- 无对 `adk-flow-core` 的硬依赖。
- 已添加基础测试（危险调用检测、语法错误、Protocol isinstance、analyze_impact）。
- **小清理（2026-12-02）**：Protocol docstring 已更新为“实现在本包”；`audit_ast_diff` 仅从 `ast_graph` 导出，不再放在 `protocols.py`；README 注明 okf 为可选依赖。

### adk-flow-core (packages/adk-flow-core) — 稳定可用

**接口契约**（`protocols.py`）：
- `StateStoreProtocol`：创建 run、CAS 状态转移、读取、prelock 证据合并、attempt 日志、活跃/历史列表
- `SpecContractProtocol`：规约字段 + `to_okf_markdown` / `from_okf_markdown`

**稳定性与打磨（2026-12-01）**：
- 已补充 `helpers.py`：`ensure_run`、`safe_transition`、`attach_spec`、`load_or_create_store`。
- 已添加独立单元测试 `packages/adk-flow-core/tests/test_core.py`（9 项全部通过：CAS、prelock、SpecContract roundtrip、路径校验、Protocol isinstance、helpers）。
- 已补充 helpers：`ensure_run`、`safe_transition`、`attach_spec`、`load_or_create_store`。
- Protocol 与实现保持一致，包可单独安装使用（requires-python 暂调为 >=3.10 以兼容当前环境，正式发布可改回 >=3.11）。
- **接口一致性优化（2026-12-02）**：`SpecContractProtocol` 补全常用字段（target_branch、extra_dependencies、spike、model_dump_json 等）；helpers 类型注解改为 Protocol，降低对具体类的耦合。

**Agent 单独使用方式**：
1. `pip install -e packages/adk-flow-core`
2. `from adk_flow_core import StateStore, SpecContract, StateStoreProtocol`
3. 直接创建 StateStore(repo_root) 管理状态，或构造 SpecContract 做规约校验与 OKF 序列化。
4. 推荐 agent 代码只依赖 Protocol，便于后续替换实现。

**兼容性**：
主包 `adk_dev_flow` 已重新导出核心类型，现有代码无需立即修改导入路径。

## 代码图谱与文档同步说明

- 核心状态与契约已迁移至独立包 `packages/adk-flow-core`。
- 原 `src/adk_dev_flow/state_store.py` 与 `models.py` 现为薄重新导出层，保证现有导入路径继续工作。
- 后续 CodeGraph / impact 分析应同时扫描 `packages/` 与 `src/`。
- `docs/core-data-flow.md` 已添加模块化进展提示。
- 建议下次执行 CPG 同步或 `adk-dev-flow-impact` 时包含新包路径。

## 文档一致性

- `docs/graph-flow.md`：已补充 Graph 模块数据流、数据边界、与 core 的接口关系，以及建议的 `CodeGraphProtocol`。
- `docs/core-data-flow.md`：已标注 StateStore / SpecContract 迁移至 `packages/adk-flow-core`。
- `docs/sandbox-flow.md`：Sandbox 数据边界与 `SandboxManagerProtocol`。
- `docs/orchestrator-flow.md`：编排层如何调用四个包。
- `docs/forge-flow.md`：Forge 数据边界与 `GitForgeProtocol`。
- `docs/cpg-cas-architecture.md`：实现路径已改到 `packages/adk-flow-graph`；主包 `ast_graph.py` 只做重新导出。
- core 包自身 `README.md` 已包含独立使用说明与 helpers 示例。

## 下一步

1. 全量 `pytest` 需要在装有 Google ADK 的环境再跑一遍；这次只跑了不导入 ADK 的测试
2. `mcp_server`、`dashboard`、`codebuddy_bridge` 仍留在主包
