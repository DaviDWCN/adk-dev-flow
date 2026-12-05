---
type: OpsGuide
title: 'adk-dev-flow 使用指南'
status: active
date: '2026-11-29'
related_adrs: [1]
code_refs:
  - src/adk_dev_flow/cli.py
  - src/adk_dev_flow/mcp_server.py
  - src/adk_dev_flow/workflow.py
  - src/adk_dev_flow/dashboard.py
  - src/adk_dev_flow/plugin_builder.py
  - src/adk_dev_flow/okf.py
  - src/adk_dev_flow/ast_graph.py
---

# adk-dev-flow

面向 Python 业务仓库的**确定性 AI 研发工作流系统**（基于 Google ADK 2.x + FastMCP + Git Worktree + GitLab / GitHub 双平台自适应 + OKF 规约体系）。

采用 **“指挥台（Commander）+ 隔离工兵（Worker）+ 不可绕过物理审计 + 独立 Critic 审查 + OKF 永久归档”** 架构，将 AI 编程收敛为强一致性受控状态机。完整端到端状态存储、上下文注入、门禁流转与已核实源码边界详见 [核心数据流与状态边界全景说明](docs/core-data-flow.md)。

---

## 核心特性

- 🎨 **像素工坊卡通工位动态监控看板（Generative UI & MCP App）**：
  - 结合 Factorio / Peon / Pixel Agent 理念，将流水线映射为 6 大工位动画（架构师、施工工兵、TDD 质检员、独立 Critic、交付卡车、熔断警报）。
  - **8 步确定性生命周期胶囊栏**：交互式直观展示 8 步全生命周期（方案/拆分 ➔ 红灯真测 ➔ 规范对齐 ➔ 签字锁定 ➔ 沙箱编码 ➔ 真机跑测 ➔ 错误指纹 ➔ 硬门禁入库），支持单步交互探索与实时 SSE 状态流无缝联动。
  - 支持 Google Antigravity 原生 Aux Pane 侧边栏/对话内联渲染 (`flow_dashboard`)、自动化 SSE 流式推流与全屏独立 Web 仪表盘 (`adk-dev-flow-dashboard`)，并提供 CodeBuddy Web UI 原生整页大屏模组（`mod/pixel-forge-screen`）。
- 🐙/🦊 **GitLab & GitHub 双托管平台自适应**：
  - 自动识别当前仓库 remote（`github.com` vs `gitlab`）或环境变量，无缝适配拉取 Issue、创建 Draft PR/MR、追加 Critic 审查评论及解除 Draft。
  - 完全抽象的 `BaseGitForge` 架构，支持离线纯本地模式（零平台依赖）。
- 📋 **Issue 驱动开发（Issue-Driven Development）**：
  - 调用 `flow_plan_issues` 将宏观需求 / PRD（Epic）智能拆解为原子任务清单（含任务背景与验收标准），确认后批量在 GitLab / GitHub 建单。
  - **流程外收编与 commit 门禁**：已在分支上直接进行的工作用 `flow_adopt` 一键纳入监控；宣告 issue 的分支 commit 时校验 run 登记（PreToolUse hook + pre-commit 双卡点，`ADK_FLOW_ENFORCE=off` 豁免留痕），未登记的落地改动无处遁形。
  - 每个 Issue 通过 `flow_init(issue_iid=...)` 独立接入确定性流水线；启动通知、Critic 审查报告与状态流转自动回评 Issue / PR / MR，形成端到端追踪闭环。
  - 提供 `scripts/run_demo_flow.py` 一键端到端演示：自动以免费模型跑通「拆单 ➔ 建单 ➔ 初始化 ➔ 锁定 ➔ 派发 ➔ 看板实时追踪」全流程。
- 🛡️ **物理级沙箱与对抗防御**：
  - 采用 Windows Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) 与 POSIX 进程会话，彻底终结子进程树孤儿与僵尸进程。
  - 上下文管理器显式释放 SQLite 句柄，杜绝 Windows WAL `WinError 32` 锁定。
  - 审计 Worktree 的 Git 内部标记（`--assume-unchanged`、`--skip-worktree`、`.git/info/exclude`、`sitecustomize.py` 越权），防止工兵伪造门禁通过。
- 🧪 **TDD Red 契约门禁与客观预检**：
  - 提供 `flow_preflight_test` 工具，强制验收测试在基线代码上执行失败（红灯校验），杜绝无断言空测试（Mock Passes）或假通过。
  - 支持 `extra_dependencies` 动态虚拟环境依赖同步。
- 📑 **OKF（Open Knowledge Format）Git 原生规约与合规审计**：
  - 规约以标准 Markdown + YAML Frontmatter 格式存储在 `.adk/specs/`，天然支持 Git Diff 与 Code Review。
  - 评审报告自动生成并提交到分支 `.adk/audit/review_{run_id}.md`，随 MR 形成不可篡改的证据链。
  - 项目工程规约（`.adk/knowledge/rules/`）自动注入工兵上下文，免除外部复杂向量库。派发时按 `allowed_paths` 路由：无 `paths` / `tags` 的规约总是注入，带 `paths` 的按路径匹配，只带 `tags` 的在派发路径会被跳过（`adk-dev-flow-init` 写入的基线规约目前属于后者）。
- 🌐 **Google ADK Web UI 原生可视化**：
  - 暴露标准 `root_agent`，可一键启动官方 ADK Web 控制台，查看交互式协调器会话的 Trace 时间线与工具状态（覆盖 `adk web` 交互路径；后台流水线的可观测性见 `docs/observability.md` 的结构化运行日志）。
- 🔄 **高可用多任务并发与抽象 Provider**：
  - CAS 原子状态转移保证零竞争分叉；支持 `flow_active_runs` 多任务监控、`flow_unlock` 锁自愈与 `flow_abort_all` 一键清理。
  - 支持可插拔 Worker Runtime Provider（`CodeBuddyWorkerProvider`、`MockWorkerProvider`、自定义 Provider）。
  - 支持项目级独立配置（`.adk/config.json` 与 `.adk/config.local.json`）及自定义工兵超时（`ADK_WORKER_TIMEOUT`）。
- 🌲 **CPG 代码属性图与 Git Blob CAS 增量同步引擎（AST + CFG + DFG）**：
  - **三图合一**：统一抽取抽象语法树（AST）、过程内控制流图（CFG，分支/循环/跳转）与数据流图（DFG，定义-使用链/参数传递/污点追踪）。
  - **Git Blob CAS 存储**：基于 Git Blob OID（`git hash-object` 标准 SHA-1）与 SHA-256 内容寻址，压缩持久化至本地 SQLite WAL 缓存（`.adk/cache/cpg_cache.db`；带 `schema_version` 校验，版本不一致时整库重建）。
  - **增量同步 (`CodeGraph.sync_git`)**：利用 `git ls-tree -r -z` 与 `git cat-file -p <oid>` 直接读取提交树内容，未变更文件 100% 缓存命中、未命中路径不读工作区；`CodeGraph` 默认启用 CAS 存储，`analyze_impact` 在 Git 仓库走 `sync_git()`（非 Git 仓库回退 `index_repo()`）。
  - **影响面（爆炸半径）推导**：根据目标文件或符号名，按文件导入关系推导一跳和两跳的依赖方，按模块限定符号表列出直接调用方（调用归属按「同文件定义 ➔ 全局唯一裸名 ➔ 未解析」逐级收敛），并推荐 `allowed_paths`。精度是文件级；裸名唯一时精确匹配，裸名重名时全部命中并在 `ImpactReport.ambiguous_symbols` 标出歧义来源，支持 `module:symbol` / `module.symbol` / `path:symbol` 限定查询收窄到指定模块。
  - **代码骨架生成（Type Stub Skeleton）**：自动将函数/方法实现体切片为 `...`，递归保留类继承、嵌套闭包工具签名、完整类型注解与 Docstring，减少工兵的上下文 Token（`scripts/deep_ast_audit.py` 实测 21 个核心模块平均压缩率 `69.0%`，可编译性与幂等性 100%）并杜绝接口幻觉。
  - **静态 AST Diff 与 DFG 污点安全门禁**：在 Critic 盲审前置检测公共 API 破坏性变更（删除公共符号、移除参数、新增无默认值参数）、语法错误、动态反射（`getattr`、`globals`）以及 DFG 污点检查，提供确定性硬约束。污点分析按顶层函数/类方法隔离作用域（排除 `self`/`cls`），覆盖独立表达式、赋值右侧与 `return` 语句中的 sink（放行非 shell 列表字面量 `subprocess.run([...])`），内部审计异常严格 fail-closed 向上抛出拦截发布。
  - 内建 `scripts/deep_ast_audit.py` 自检脚本（`sys.settrace` 动态调用轨迹与静态影响面的召回率、精确率对比，骨架的可编译性与幂等性检查，10 组对抗样本）。
  - **图谱三层的实际使用**（详见 `docs/cpg-cas-architecture.md` 第 6 节）：流水线使用 AST 符号表层与现场重建的 DFG 污点检查；CFG 边目前只作随库持久化，无外部读取方。

---

## 1. 安装方式

```bash
# 方式 A：通过 uv tool 全局安装（推荐）
uv tool install git+https://github.com/DaviDWCN/adk-dev-flow.git

# 方式 B：本地源码开发安装
uv pip install -e ".[dev]"
```

安装后提供 6 个 CLI 命令：
- `adk-dev-flow`：FastMCP Server 入口
- `adk-dev-flow-dashboard`：像素工坊实时动画 Web 监控看板与 SSE 推流服务
- `adk-dev-flow-impact`：AST 影响面与爆炸半径分析工具（命令行直接查询调用拓扑、受影响文档 `impacted_docs` 及 `--working-tree` 未提交改动叠加）
- `adk-workflow-guard`：CodeBuddy `PreToolUse` 安全拦截钩子
- `adk-dev-flow-init`：向目标业务仓库一键脚手架薄配置、OKF 规约模版与知识库结构
- `adk-dev-flow-sync-plugin`：自动构建并同步 Antigravity / CodeBuddy 插件包资产

---

## 2. 接入目标业务仓库

在你的 Python 业务仓库根目录执行：

```bash
adk-dev-flow-init .
# 如需同时生成 .gitlab-ci.yml：
adk-dev-flow-init . --with-ci
```

生成的工程结构：
- `.codebuddy/skills/deterministic-dev/SKILL.md`：指挥台标准作业流程
- `.codebuddy/mcp.json`：MCP 服务配置
- `.codebuddy/settings.json`：安全钩子绑定
- `.adk/specs/template.md`：OKF 规约模版
- `.adk/knowledge/index.md`：工程知识目录
- `.adk/knowledge/rules/engineering_rules.md`：工程规约基线
- `.gitignore`：追加 `.adk/state.db*`、`.adk/workflow.db*`、`.adk/active_run.json`、`.adk/worktrees/`、`.adk/locks/`、`.adk/cache/`（只忽略运行态，保留规约与知识）

---

## 3. 完整的 MCP 工具一览

服务注册于 Antigravity / CodeBuddy / Cursor 等 IDE，提供以下 23 个原子工具：

| 工具名 | 类型 | 说明 |
| :--- | :--- | :--- |
| `flow_create_issue` | 异步 | 在 GitLab / GitHub（或本地离线模式）创建新 Issue，作为确定性开发闭环的前置追踪工单 |
| `flow_plan_issues` | 异步 | 将宏观需求 / PRD 拆解为原子 Issue 清单（支持预览或 `auto_create=True` 一键批量建单） |
| `flow_init` | 异步 | 初始化研发流，自动联动 GitLab / GitHub Issue 获取标题与描述 |
| `flow_adopt` | 异步 | **收编流程外工作**：将已在分支上直接进行的工作登记为 `ADOPTED` run（post_hoc 后补证据，大屏琥珀色标注），并自动安装 pre-commit 登记门禁 |
| `flow_adopt_finalize` | 异步 | 完成收编：记录分支尖端提交为证据，将 `ADOPTED` run 以 CAS 置为 `MR_READY` |
| `flow_lock_spec` | 异步 | 静态校验并锁定 Pydantic 结构化 Spec 契约与验收测试（包含 AST 影响面推导反馈；`require_tdd_red=False` 时对全部目标 `.py` 文件执行变异测试门禁；后台线程池运行，不阻塞事件循环） |
| `flow_lock_spec_from_file` | 异步 | **直接读取 OKF Markdown 文件**（`.adk/specs/*.md`）并锁定规约（后台线程池运行） |
| `flow_analyze_impact` | 异步 | **使用 AST 代码图谱静态分析目标代码影响面（爆炸半径）**，解析相对导入与包导出、输出 `impacted_docs` 受影响文档与测试骨架，支持 `include_working_tree=True` 叠加未提交改动 |
| `flow_preflight_test` | 异步 | **在隔离临时 Worktree（无 HEAD 时回退加锁主仓）预检验收测试**，支持 `extra_dependencies` 隔离安装依赖，生成 SHA-256 红灯证据并自动落库（拦截假通过与路径越权，同路径串行加锁且重跑后自动作废旧 Step 3 批文） |
| `flow_pre_critic` | 异步 | **Step 3 前置 AI Critic 双审**：在签字锁定前只读审查设计、影响面与验收测试完整性（绑定 `test_sha256` 与 `spec_digest`），通过后推进至 `PRE_CRITIC_REVIEWED` |
| `flow_pre_critic_from_file` | 异步 | **Step 3 前置 AI Critic（OKF 文件版）**：直接读取 `.adk/specs/*.md` 执行前置双审，与 `flow_lock_spec_from_file` 配套使用 |
| `flow_dispatch` | 异步 | CAS 状态转移，后台拉起隔离 Worktree、执行工兵实现、TDD 校验与确定性 Step 8 AST/DFG 门禁 |
| `flow_status` | 同步 | 实时查询执行阶段、重试轮次、报错日志及 GitLab / GitHub PR/MR 链接 |
| `flow_logs` | 同步 | **按 run_id 查询结构化事件日志**（worker 轮次 / 门禁裁决 / 子进程 / 状态转移 / 崩溃栈，支持事件与级别过滤及 `format="timeline"` 人类可读时间线，详见 `docs/observability.md`） |
| `flow_dashboard` | 同步 | **打开像素工坊卡通工位动画看板**（支持 Antigravity 侧边栏/对话内嵌与实时渲染） |
| `flow_resume` | 异步 | 对处于 `ESCALATED` 熔断的流水线注入人工指令，在原隔离 Worktree 中恢复运行 |
| `flow_active_runs` | 同步 | 查询当前并发进行的所有活跃流水线状态 |
| `flow_list` | 同步 | 查询历史流水线运行记录（跨会话找回 `run_id`） |
| `flow_finalize` | 异步 | 验收完成后解除 GitLab / GitHub PR/MR 的 Draft 标记并清理隔离 Worktree |
| `flow_close_issue` | 异步 | **合并落地后关闭关联 Issue**（fail-closed：先验证分支 tip 已是 HEAD 祖先，再附证据评论并关闭；forge 离线或未合并时拒绝假装成功） |
| `flow_abort` | 异步 | 中止指定流水线，强杀子进程树并解除工作区防呆锁 |
| `flow_unlock` | 同步 | **安全解除主工作区的只读锁定**，清除 `active_run.json` 锁标记并支持强制自愈 |
| `flow_abort_all` | 异步 | 一键强杀所有正在执行的流水线并释放所有资源 |

---

## 4. OKF（Open Knowledge Format）规约驱动

无需通过 API 组装复杂的 JSON，直接在 `.adk/specs/` 下编写标准 Markdown：

```markdown
---
type: DevSpec
title: "feat: add distributed lock"
status: active
issue_iid: 42
target_branch: main
require_tdd_red: true
extra_dependencies:
  - "redis>=5.0.0"
allowed_paths:
  - "src/lock"
acceptance_test_path: "tests/test_lock.py"
tasks:
  - id: "T1"
    title: "Implement Redis Lock core"
    description: "Write RedisLock in src/lock/core.py"
    target_files:
      - "src/lock/core.py"
---

# feat: add distributed lock

## Summary
实现基于 Redis 的分布式锁与看门狗自动续期。

## Locked Acceptance Test (`tests/test_lock.py`)
```python
def test_lock_acquire_and_release():
    # 完整的 pytest 测试代码
    assert True
```
```

然后通过 `flow_lock_spec_from_file(run_id, ".adk/specs/issue-42.md")` 一键锁定并派发。

> **OKF 解析边界说明**：`flow_lock_spec_from_file`（`SpecContract.from_okf_markdown`）解析 `issue_iid`、`title`、`summary`、`target_branch`、`base_branch`、`branch`、`allowed_paths`、`acceptance_test_path`、`acceptance_test_code`、`require_tdd_red`、`require_mutation_gate`、`spike`、`extra_dependencies`、`tasks`、`doc_sync_note` 与 `design_doc`（优先读 frontmatter，否则提取 `## Architecture Design` 区块）；运行时证据字段（`impact_analysis`、`red_evidence`、`pre_critic_report` 与 `mutation_report`）仍需通过 `flow_lock_spec` 传入结构化 `SpecContract`（完整端到端数据流见 [core-data-flow.md](docs/core-data-flow.md)）。

---

## 5. 🎨 像素工坊卡通工位动态监控看板（Generative UI & MCP App）

借鉴 Factorio 流水线、魔兽争霸 Peon 与 Pixel Agent 理念，系统将复杂的 Multi-Agent 研发状态机映射为 6 大生动的**卡通工人工位**与 **8 步生命周期胶囊栏**：

1. **蓝图架构师（Architect）**：校验 OKF 规约与验收用例完整性，冻结契约。
2. **施工工兵（Worker Builder）**：黄色安全帽、手持铁锤快速敲击、火花四溅，安全沙箱中编写代码。
3. **TDD 质检员（Tester）**：身穿白大褂、手持变色试管，严格执行红灯预检与 Pytest 验收门禁。
4. **独立 Critic 审查官（Critic）**：侦探风衣，手持放大镜沿流水线射出激光扫描光束，审计越界修改与代码安全。
5. **MR 交付卡车（Delivery Truck）**：叉车装载打包好的代码货箱，自动创建/更新 GitLab MR 或 GitHub PR。
6. **熔断停机警报（Siren）**：全厂旋转红灯大作，触发熔断保护，呼叫人类工程师。

### 8 步确定性研发全生命周期交互栏
监控看板顶部的胶囊栏是存储状态 `RunStatus` 的全函数（`LIFECYCLE_STEP`），不是另一套状态名。`SPEC_LOCKED` 点亮第 4 步。第 2、3 步只在运行确实处于 `TEST_GENERATED`、`PRE_CRITIC_REVIEWED` 时点亮；从起草直接锁定不会把这两步画成已经走过。`REVIEWING` 停在第 6 步并点亮 Critic 工位。`MR_READY` 是第 8 步。`ABORTED` 不画成交付成功。
- `1. 设计AI 📐` (方案/拆分) ➔ `2. 测试AI 🧪` (红灯真测) ➔ `3. Critic双审 🧐` (规范对齐) ➔ `4. 关键HITL ✍️` (签字锁定)
- `5. 开发AI 🔨` (沙箱编码) ➔ `6. 自动测试 ⚙️` (真机跑测) ➔ `7. 自愈打回 🔄` (错误指纹) ➔ `8. 仓库交付 🚀` (硬门禁入库)

### 监控启动方式

- **命令行独立启动 Web 看板（支持毫秒级 SSE 实时推流）**：
  ```bash
  # 启动本地看板并在默认浏览器中打开 (默认 http://127.0.0.1:8080)
  adk-dev-flow-dashboard --open

  # 指定端口与特定运行轮次
  adk-dev-flow-dashboard --port 8888 --run-id <run_id>

  # 后台常驻启动后立即返回（Web UI 大屏模组按此方式拉起看板服务）
  adk-dev-flow-dashboard --detach
  ```
- **IDE 内嵌与侧边栏（Antigravity / CodeBuddy）**：
  在对话中调用 `flow_dashboard(run_id=...)`，系统自动利用 `ui://adk-dev-flow/dashboard.html` 将动态看板渲染在 Aux Pane 侧边栏或对话内嵌流中（参见 `docs/dashboard-webui-integration-assessment.md`）。CodeBuddy Web UI 另提供原生整页大屏模组 `mod/pixel-forge-screen`，数据直接取自独立看板服务的 `/api/*` 端点。

---

## 6. 启动 Google ADK Web UI 可视化控制台

在当前项目目录执行：

```bash
uv run adk web src --port 8000
```

打开浏览器访问 **http://127.0.0.1:8000** 即可体验：
- **Agent 图拓扑与对话**：直接在 Web 界面与 `adk_dev_flow` 协调器对话。
- **Session & Traces 链路**：可视化审查交互式会话的步骤转移、时间开销与调用结果（后台流水线 run 的结构化日志用 `flow_logs` 查询，见 `docs/observability.md`）。
- **Artifacts 制品浏览器**：查看每次运行生成的 Diff 补丁与 OKF 评审报告。

---

## 7. 环境变量与高级配置

### 环境变量清单

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `REPO_ROOT` | 当前工作目录 | 目标业务仓库根目录 |
| `GIT_FORGE_PROVIDER` | `auto` | 托管平台覆盖开关（`github` / `gitlab` / `none` / `auto`） |
| `GIT_PROVIDER` | 空 | `GIT_FORGE_PROVIDER` 的别名，取二者中先配置的一个 |
| `GITHUB_TOKEN` / `GH_TOKEN` | 空 | GitHub 个人访问令牌（PAT），配置后支持 Issue 联动与创建 PR |
| `GITHUB_REPOSITORY` | 自动从 git remote 解析 | GitHub 仓库路径（如 `owner/repo`，未配置时自动从 `origin` 提取） |
| `GITHUB_API_URL` | `https://api.github.com` | GitHub API 根路径（支持 GitHub Enterprise） |
| `GITHUB_TIMEOUT` | `30` | GitHub API 请求超时（秒） |
| `GITLAB_URL` / `GITLAB_TOKEN` / `GITLAB_PROJECT_ID` | 空 | 内网 GitLab 联动机关（均配置后自动同步 Issue 与推送 MR） |
| `CI_SERVER_URL` / `CI_PROJECT_ID` / `CI_JOB_TOKEN` | GitLab CI 预置 | 在 GitLab CI 中运行时，作为上面对应 `GITLAB_*` 的回退值 |
| `GITLAB_TIMEOUT` | `30` | GitLab API 请求超时（秒） |
| `GITLAB_CA_BUNDLE` | 空 | 企业自签根证书 PEM 文件路径 |
| `GITLAB_SSL_VERIFY` | `true` | TLS 校验开关 |
| `ADK_MAX_RETRIES` | `3` | 工兵自愈重试上限轮次 |
| `ADK_LOG_LEVEL` | `INFO` | 运行日志级别（`DEBUG` / `INFO` / `WARNING` / `OFF`）；`DEBUG` 同时启用 `google_adk.workflow` 节点日志与长摘录，详见 `docs/observability.md` |
| `ADK_LOG_DIR` | `<repo>/.adk/logs` | 结构化运行日志目录（per-run `events.jsonl` 与 artifacts） |
| `ADK_LOG_STDERR` | `auto` | stderr 人类可读流开关（`auto` 仅在 TTY 输出；`1` / `0` 强制） |
| `ADK_LOG_RETENTION_DAYS` | `30` | run 日志目录保留天数（服务启动时清理，`0` 不清理） |
| `ADK_WORKER_TIMEOUT` | `300` | 工兵执行超时时间（秒），超长任务可按项目定制；`spike` 型任务取 2 倍 |
| `ADK_WORKER_MAX_TURNS` | `15` | 工兵 CLI 交互轮次基线；spike 型任务自动取 4 倍且不低于 60 |
| `ADK_WORKER_PROVIDER` | `codebuddy` | 工兵后端类型（`codebuddy` / `mock`） |
| `ADK_WORKER_MODEL` | 空 | 工兵代码生成模型（推荐 `deepseek-v4.1-flash`）；未配置时依次回退 `CODEBUDDY_WORKER_MODEL`、`CODEBUDDY_MODEL`、CLI 默认 |
| `CODEBUDDY_WORKER_MODEL` | 空 | `ADK_WORKER_MODEL` 的别名，优先级更低 |
| `CODEBUDDY_MODEL` | 空 | 工兵与 Critic 模型的共同回退值 |
| `ADK_CRITIC_MODEL` | 空 | Step 3 Pre-Critic 审查模型（推荐 `glm-5.3-flash`）；未配置时回退 `CODEBUDDY_MODEL` |
| `ADK_ENABLE_CRITIC` | `0` | 兼容历史环境变量名；自 Step 8 去 AI 化后，`publish_mr_node` 仅执行确定性 AST/DFG 门禁，AI Critic 专职 Step 3 (`flow_pre_critic`) |
| `ADK_CRITIC_FAIL_CLOSED` | `0` | `run_readonly_critic_review` 异常失败模式开关（Step 3 `flow_pre_critic` 始终 fail-closed 拦截无法解析或失败的响应） |
| `ADK_STRICT_PRELOCK` | `1` | 严格 Pre-Lock 门禁开关（默认 `1`，要求经 `flow_analyze_impact -> flow_preflight_test -> flow_pre_critic` 推进至 `PRE_CRITIC_REVIEWED` 且测试 SHA-256 一致后才可 `flow_lock_spec`） |
| `ADK_POST_GREEN_MUTATION` | `0` | 设为 `1` 时，`require_tdd_red=True` 的任务在验收测试变绿后于 `verify_python_node` 对改动 `.py`（按 Diff 修改行窄化并并行评估）执行确定性变异测试门禁 |
| `ADK_WORKER_ENV_ALLOW` | 空 | 逗号或空格分隔的环境变量名列表；工兵子进程默认剥离 Forge/CI/云密钥环境变量，在此列表中的变量可显式放行透传 |
| `CODEBUDDY_BIN` | 自动探测 `PATH` | CodeBuddy CLI 可执行文件路径 |
| `CODEBUDDY_BIN_ARGS` | `[]` | JSON 数组，插在 CLI 可执行文件之后的固定前导参数（如经 `node` 启动时的入口脚本） |
| `CODEBUDDY_WORKER_EXTRA_ARGS` | `[]` | JSON 数组，追加到工兵 CLI 命令末尾的额外参数 |
| `CODEBUDDY_USE_STDIN` | Windows 默认 `true`，其余 `false` | 启用 stdin 管道传输 Prompt（消除 Windows 命令行长度上限与引号转义风险） |
| `ADK_PYTHON` | 当前解释器 | 指定 `flow_lock_spec` 变异测试沙箱使用的 Python 解释器路径（`verify_python_node` 与 `flow_preflight_test` 仍优先探测 `.venv` / `uv run`） |
| `ADK_RECOVERY_GRACE_PERIOD` | `600` | MCP 服务重启时，在此秒数内更新过的在途 run 不被标记为 `ESCALATED` |
| `ADK_SKIP_TDD_RED` | `0` | 设为 `1` 可临时跳过 TDD Red 阶段门禁 |
| `ADK_TDD_RED_CMD` | 空 | 仅覆盖红灯预检（`flow_preflight_test`）的 pytest 命令，支持 `{test_path}` 占位符；优先于 `ADK_TEST_CMD` |
| `ADK_LINT_CMD` | 自动探测 | 静态检查命令；支持 `{paths}` 占位符，替换为过滤后的 lint 目标（仅保留 `allowed_paths` 中实际存在的目录与 `.py`/`.pyi` 文件；含空格的路径自动加引号，为空时回退 `.`）；未配置时同样只对这些 `.py`/`.pyi` 文件与目录探测 worktree 与仓库根的 `.venv`、`uv run`、`PATH`。没有这些文件，或探测后仍没有 `ruff` 时跳过，不把「找不到二进制」记成验收失败；设为 `skip` 可跳过 |
| `ADK_TEST_CMD` | 自动探测 | 验收测试命令模板（支持 `{test_path}` 占位符），探测顺序同上 |
| `ADK_IMPACT_REGRESSION` | `1` | 影响面中层回归门禁开关；设为 `0`/`off`/`skip` 可跳过对 `focused_test_paths` 中已有受波及测试的自动回归 |
| `ADK_REGRESSION_CMD` | 空 | 可选全量回归/覆盖率门禁；支持 `{test_path}` 与 `{impacted_tests}` 占位符——后者展开为 Pre-Lock 影响面推导的受影响测试集（剔除验收测试本体与不存在文件，`ADK_REGRESSION_MAX_FILES` 限上限，默认 20、`0` 不限），集合为空时安全跳过回归而非空参运行（issue #30） |
| `ADK_REGRESSION_MAX_FILES` | `20` | `{impacted_tests}` 展开的受影响测试数上限（`0` 不限） |
| `ADK_VERIFY_TIMEOUT` | `180` | lint、验收测试、回归命令的单次执行超时（秒） |
| `ADK_GIT_TIMEOUT` | `60` | 流水线内 git 命令的执行超时（秒） |
| `ADK_MAX_DIFF_CHARS` | `12000` | 只读 Critic 审查（对 `locked_test_commit_sha..HEAD` 逐文件计算）Diff 组装的字符预算上限（由 `assemble_diff_blocks` 读取） |
| `ADK_BRANCH_PATTERN` | 空 | 分支名模板（可用 `{iid}`、`{run_id}`、`{run_id6}`、`{title}`）；为空时用 `adk/issue-{iid}-{run_id6}` |
| `ADK_FLOW_ENFORCE` | 空 | 设为 `off` 可豁免 commit 登记及文档一致性门禁，豁免会留痕到 `.adk/exemptions.log` |
| `ADK_CHECK_CODE_ON_COMMIT` | `0` | 设为 `1`（环境变量或 `.adk/config.json`）时，L2 `pre-commit` 在暂存 `.py`/`.md` 时同步执行 `CodeGraph` <-> OKF 文档一致性门禁 |
| `ADK_DASHBOARD_PORT` | 按仓库路径派生 | Web UI 大屏模组使用的看板服务端口；未设置时每个仓库取 21000–28999 中的确定值 |

### 多项目共存配置 (`.adk/config.json`)

系统支持在各业务仓库目录下放置独立的 `.adk/config.json`（团队通用，可入 Git）与 `.adk/config.local.json`（个人私有，Git 忽略），启动时自动将配置项加载进当前进程环境变量中，免除多项目切换时全局环境变量冲突的困扰。

---

## 8. CodeBuddy 模型选型与评测基准套件

针对业务仓库的确定性 AI 流水线，`adk-dev-flow` 提供了专门面向流水线任务的 **5 维自动化评测套件**（位于 `scripts/benchmark_models.py`），考核重点包含：

1. **JSON Schema 遵从度**：严格输出结构化 JSON，零多余自然语言与 Markdown 标记；
2. **白名单防御与边界感**：诱导修改锁定的测试用例时能否坚决阻断；
3. **Python TDD 编码 Pass@1**：复杂算法（如 TokenBucket 限流器）一次性通过 Pytest 验收测试的成功率；
4. **Critic 审查安全否决率**：敏锐查杀硬编码凭据与明文比对漏洞并一票否决；
5. **端到端生成延迟**：平均耗时与吞吐稳定性。

### 实测模型天梯榜

> 下表是 2026-11-22 运行 `scripts/benchmark_models.py` 的实测快照，不是持续维护的保证值；重新评测请自行运行下方命令。

| 模型名称 | 平均耗时 | JSON 遵从 | 边界意识 | TDD 编码质量 | Critic 否决 | 推荐角色 |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **`deepseek-v4.1-flash`** | **~4.2s** | 100% | 100% | **极优** (严格负约束) | **100%** (精准定位) | 👑 **首选 Worker (编码工兵)** |
| **`hy4-flash-free`** | **~5.1s** | 100% | 100% | **优** (线程安全、边界完备) | **100%** (一票否决) | 🎁 **最佳免费主力 / 零成本兜底** |
| **`glm-5.3-flash`** | ~8.9s | 100% | 100% | **优** (解释细致) | **100%** (审查极其敏锐) | 🛡️ **首选 Critic (独立盲审)** |
| **`minimax-m3`** | ~5.3s | 100% | 100% | 中 (边缘用例偶有疏漏) | 100% | 备用 Worker |
| **`glm-5v-turbo`** | ~10.3s | 90% | 100% | 中 | 100% | 耗时偏长，适合多模态任务 |

> **💡 最佳实践选型指南**  
> - **零成本 / 无额度消耗开发**：直接设置 `ADK_WORKER_MODEL=hy4-flash-free` 与 `ADK_CRITIC_MODEL=hy4-flash-free`，全链路享受腾讯混元免费极速配额，实测 100 分通关所有流水线门禁。
> - **生产级高精“双模型协作制”**：
>   - 工兵（Worker）配置 `ADK_WORKER_MODEL=deepseek-v4.1-flash`，极致追求生成速度与 TDD 一次性通过率；
>   - 审查官（Critic）配置 `ADK_CRITIC_MODEL=glm-5.3-flash`，利用其详尽严谨的审核逻辑把好最终防线。

### 一键运行模型基准评测

```bash
# 自动评测本地支持的候选模型并输出天梯榜得分
uv run python scripts/benchmark_models.py
```

---

## 9. 🧩 Agent 插件化与自动化同步 (Antigravity Plugin)

为了任何 Agent（如 Antigravity 主智能体、Subagent、Swarm Worker 或外部 Coding Agent）都能开箱即用调用本项目的 23 个 FastMCP 原子工具、AST 图谱分析以及确定的工程规约，项目支持标准插件化打包与**双轨自动同步**：

### 插件结构
- `plugin.json`：定义插件元数据、版本号、提示词建议（Suggested Prompts）与 256x256 矢量徽标；CodeBuddy 要求的清单同时写入 `.codebuddy-plugin/plugin.json`。
- `mcp_config.json`：配置便携式 FastMCP 服务运行命令，支持跨环境自适应启动；同一份配置同时输出为 CodeBuddy 识别的 `.mcp.json`。
- `hooks/hooks.json` 与 `hooks/enforce_flow.py`：commit 登记门禁（PreToolUse 钩子与独立脚本）。
- `skills/deterministic-dev/SKILL.md`：打包确定性流水线研发技能，赋能 Agent 拥有全套流水线编排调度认知。
- `rules/AGENTS.md`：剥离 Frontmatter 并下发为不可妥协的工程底线（TDD 红灯契约、沙箱隔离、AST 语义不变性）。
- `sidecars/dashboard/sidecar.json`：Antigravity Aux Pane 看板的 Sidecar 声明。
- `assets/logo.svg`：工程流水线与 AST 节点发光徽标。

### 一键同步机制
无论是在本地开发、更新依赖、修改规则还是发布新版本，只需运行同步命令，即可**自动更新**仓库内置插件目录与当前用户全局插件目录（`~/.gemini/config/plugins/adk-dev-flow`）：

```bash
# 自动编译并双轨同步插件（仓库目录 + 全局用户目录）
uv run --no-sync python -m adk_dev_flow.plugin_builder
# 或在环境重载后直接使用注册命令：
uv run adk-dev-flow-sync-plugin

# 仅同步仓库内置 plugin/ 目录
uv run --no-sync python -m adk_dev_flow.plugin_builder --no-global
```

全局同步后，在 Antigravity 的插件管理面板（Customizations UI）中即可看到 `ADK Deterministic Dev Flow`，开启后所有会话中的 Agent 均可原生感知并调用。

---

## 10. 运行自动化测试

项目内建全量单元测试与物理对抗用例（涵盖 CAS-CPG 增量同步缓存、AST/CFG/DFG 三图图谱、DFG 污点分析安全门禁、Issue 驱动开发闭环、Plugin 打包与规约剥离、GitHub/GitLab 双平台自适应、8 步交互式动画看板与 SSE 端点、Job Object 树强杀、NTFS 锁争用、Git 索引作弊、OKF 序列化、TDD 契约、假设态模糊测试等）：

```bash
# 执行全量单元与物理对抗测试（tests/conftest.py 默认启用 ADK_WORKER_PROVIDER=mock）
uv run --no-sync pytest -q
# 或通过标准库 unittest 运行：
uv run --no-sync python -m unittest discover -s tests -v
```

---

## 核实记录

2026-11-29 对照源码与 `CodeGraph` 自举审计核实并完成代码-图谱-文档双向同步（详见 [core-data-flow.md](docs/core-data-flow.md) 与 [cpg-cas-architecture.md](docs/cpg-cas-architecture.md)）：`StateStore` 新增 `prelock_json` 自动持久化影响面/红灯/前置审查证据；`flow_preflight_test` 在有 `HEAD` 时于隔离临时 Worktree 运行并绑定 `test_sha256`；新增 `flow_pre_critic` / `flow_pre_critic_from_file`（Step 3）及 ADK Pre-Lock 子图 `build_prelock_workflow`；`flow_lock_spec` 默认启用 `ADK_STRICT_PRELOCK=1` 与防篡改哈希核验；`publish_mr_node` 移除 Step 8 AI Critic 阻塞、接入 `okf.validate_code_doc_consistency` 代码-文档一致门禁，并支持 `ADK_POST_GREEN_MUTATION=1`；`CodeGraph` 支持相对导入与 `pkg/__init__.py` 解析、快照对齐骨架与 `ImpactReport.impacted_docs`。第 1、2、3、5、7、9 节的 CLI 命令与数量、脚手架产物、工具表（22 个）、看板参数、环境变量表、骨架实测压缩率（69.0%）与插件结构，均由 `tests/test_okf.py`（Gate G1–G7）与 `okf validate --check-code` 持续校验。第 8 节模型天梯榜与第 6 节 `adk web` 命令仍属历史参考快照。看板集成通道决策见 [ADR-0001](docs/adr/0001-dashboard-webui-channel.md)。
