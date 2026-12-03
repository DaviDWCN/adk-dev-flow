---
type: ArchitectureDoc
title: 'CPG (Code Property Graph) 与 CAS 增量同步架构设计'
status: active
component: cpg-cas
date: '2026-11-29'
code_refs:
  - packages/adk-flow-graph/src/adk_flow_graph/cpg.py
  - packages/adk-flow-graph/src/adk_flow_graph/ast_graph.py
  - packages/adk-flow-graph/src/adk_flow_graph/resource_graph.py
  - packages/adk-flow-okf/src/adk_flow_okf/okf.py
  - src/adk_dev_flow/okf.py
---

# CPG (Code Property Graph) 与 CAS 增量同步架构设计

## 1. 架构背景与设计动机

在大语言模型（LLM）驱动的软件工程（Software Engineering Agents）场景下，Agent 需要频繁理解复杂代码库的结构与调用关系。传统的静态分析方案面临两个核心痛点：

1. **AST 表达力局限**：单一 AST（抽象语法树）仅表达代码的句法嵌套与顶层声明，缺乏过程内的控制流路径（分支条件、循环跳转）与数据流传递（变量定义-使用链、参数传递与污点扩散）。这导致 Agent 在评估变更影响时，无法深入判断参数流动与分支可达性。
2. **重复解析开销与陈旧性问题**：在千级文件的中大型 Python 仓库中，全量 AST 遍历与图谱构建耗时常在数百毫秒到数秒级别。如果依赖驻留后台的 LSP 或 Watchdog 守护进程，则引入了跨平台进程泄漏与文件锁定的工程风险；如果每次无状态全量扫描，则严重拖慢流水线决策响应速度。

为此，`adk-dev-flow` 引入了 **“三图合一 CPG (Code Property Graph) + Git Blob CAS (Content-Addressable Storage) 增量同步引擎”**。

---

## 2. 三图合一数据模型 (AST + CFG + DFG)

CPG 将代码的多维属性统一收敛为标准数据模型（见 `packages/adk-flow-graph/src/adk_flow_graph/cpg.py`）：

```
┌────────────────────────────────────────────────────────┐
│                   FileCpg                              │
│                                                        │
│  ┌──────────────────┐  ┌─────────────────────────────┐ │
│  │   FileAstInfo    │  │          CfgNode            │ │
│  │                  │  │  - id: int                  │ │
│  │  - definitions   │  │  - label: str               │ │
│  │  - imports       │  │  - node_type: entry/exit... │ │
│  │  - syntax_valid  │  └──────────────┬──────────────┘ │
│  └──────────────────┘                 │                │
│                                       ▼                │
│  ┌──────────────────┐  ┌─────────────────────────────┐ │
│  │     DfgEdge      │  │          CfgEdge            │ │
│  │                  │  │                             │ │
│  │  - source_var    │  │  - source / target: int     │ │
│  │  - target_var    │  │  - kind: branch_true /      │ │
│  │  - kind: def_use │  │          branch_false /     │ │
│  │          param   │  │          loop_body / jump   │ │
│  └──────────────────┘  └─────────────────────────────┘ │
└────────────────────────────────────────────────────────┘
```

### 2.1 过程内控制流图 (Intra-procedural CFG)
- **节点类型 (`CfgNode.node_type`)**：`entry`（函数入口）、`exit`（出口）、`branch_cond`（If 条件）、`loop_cond`（For/While 条件）、`statement`（常规语句）、`return`。
- **边转移语义 (`CfgEdge.kind`)**：
  - `branch_true` / `branch_false`：If 分支的 True/False 走向；
  - `loop_body` / `loop_exit`：循环展开与跳出循环；
  - `next`：顺序前驱后继执行；
  - `jump`：Return 语句跳转至函数 Exit 节点。

构建器（`CpgBuilder._visit_stmt`）支持展开 `if`（保留两分支到达定义行集合）、`for`/`async for`/`while`（含迭代变量 `def_use` 边）、`with`/`async with`、`try`/`except`/`else`/`finally`、`match`、赋值、嵌套函数/类定义（隔离内层局部变量，仅继承未被遮蔽的闭包捕获）及 `return`；其余简单表达式语句记录为 `statement` 节点并追踪调用实参。

### 2.2 数据流图 (Data Flow Graph, DFG)
- **边依赖语义 (`DfgEdge.kind`)**：
  - `def_use`：变量赋值到后续引用的数据传递；
  - `param_pass`：实参传递到函数/方法调用的数据传递（标记为 `call:<func>@line`）；
  - `taint_prop`：多级赋值的潜在污点传播。

---

## 3. Git Blob CAS 存储引擎 (`CpgStore`)

### 3.1 确定性内容寻址公式
CAS 彻底抛弃易失的操作系统文件修改时间（`mtime`），采用 Git 原生的 Blob Object ID 作为唯一主键：

$$\text{Blob OID} = \text{SHA-1}\left(\text{"blob "} + \text{len(bytes)} + \text{"\\0"} + \text{bytes}\right)$$

与 `git hash-object` 的输出实现 100% 字节级一致。只要文件内容不变，其 Blob OID 永恒不变；一旦内容修改，哈希即刻漂移。

### 3.2 高并发无锁 SQLite WAL 存储
存储文件默认位于项目本地 `.adk/cache/cpg_cache.db`（支持自定义路径及 `schema_version` 校验重建）：
- **WAL 模式**：执行 `PRAGMA journal_mode = WAL;` 与 `PRAGMA synchronous = NORMAL;`，实现高并发读写与极高写入吞吐。
- **防止锁争用**：显式设置 `PRAGMA busy_timeout = 5000;`。
- **zlib 冷热分离压缩**：`cpg_blob_cache` 将轻量 `ast_json_zlib`（`FileAstInfo`，约占 14% 体积）与重型 `cpg_json_zlib`（过程内 CFG/DFG 载荷，约占 86% 体积）分列压缩存储。`sync_git` / `analyze_impact` 仅解压 AST 层并将 CFG/DFG 挂载为惰性加载器，按需调用 `get_blob_flow` / `trace_data_flow` 时才解压。另设 `cpg_resource_cache` 表缓存非 Python 资源扫描结果。
- **跨平台资源治理**：提供 `close()`、`__enter__` 与 `__exit__`，确保在 Windows 平台上安全释放文件锁句柄，彻底杜绝 `WinError 32`。

---

## 4. Git 增量同步算法 (`CodeGraph.sync_git`)

增量同步引擎通过与底层 Git 树直接对话，实现零多余解析：

```mermaid
flowchart TD
    Start["调用 CodeGraph.sync_git()"] --> RevParse["git rev-parse HEAD 获取当前 Commit SHA"]
    RevParse --> LsTree["git ls-tree -r -z 获取全量 .py 文件的 Blob OID"]
    LsTree --> Loop["遍历树中每一个 Python 文件"]
    Loop --> CheckCAS{"CpgStore 包含该 Blob OID?"}
    CheckCAS -- "命中 (Hit)" --> Hit["直接从 SQLite 读取并解压 FileCpg (无需解析)"]
    CheckCAS -- "未命中 (Miss)" --> Miss["读取文件内容 / git cat-file"]
    Miss --> Parse["执行 AST Parse + CFG/DFG 构建"]
    Parse --> PutCAS["写入 CpgStore 缓存并压缩入库"]
    Hit --> Merge["汇聚入 CodeGraph 内存索引"]
    PutCAS --> Merge
    Merge --> RebuildDeps["_build_dependencies() 重建跨文件 import 依赖与符号调用拓扑"]
    RebuildDeps --> Snapshot["保存 Commit Snapshot 到 CpgStore"]
    Snapshot --> Done["同步完成"]
```

### 增量效果与调用方
- **初次全量索引**：构建 AST + CFG + DFG 并写入 CAS 缓存；
- **后续增量同步**：只要没有提交新的 Git Blob，100% 命中缓存，`parsed_files` 为 0；
- **单文件变更**：仅针对该变更文件的单个 Blob 进行重新解析，其余文件直接复用。
- **耗时**：每次同步包含 `git rev-parse` 和 `git ls-tree` 两次子进程调用；实测数字见文末核实记录。
- **调用方**：`CodeGraph` 默认启用 `CpgStore(.adk/cache/cpg_cache.db)`（当前 `SCHEMA_VERSION = 6`）。`CodeGraph.sync_git` 在扫描树前优先读取 `cpg_commit_snapshots`（同步读取 `.py` 与非 Python 资源 Blob 快照），命中相同 `commit_sha` 时跳过 `git ls-tree`，并通过 `git_tree_paths` 纯树视图判断 `plugin/<bundle>` Python 忽略规则（不读取工作区磁盘）；`_build_dependencies()` 基于预构建的 `method_suffix_index` 以 $O(1)$ 完成方法后缀检索，并通过 `last_edges_commit_oid` 跳过纯净同 commit 的重复 `replace_repo_edges` 写入。`sync_working_tree()` 在 CAS 底座上叠加工作区未提交 `.py` 与资源改动后仅执行单次 `_build_dependencies()`，供 `flow_lock_spec`、`prelock_impact_node`、`_build_ast_context` 与 Step 8 文档一致性检查使用；`flow_analyze_impact` 默认走 `sync_git()`（`include_working_tree=True` 时走 `sync_working_tree()`，支持可选 `auto_narrow_from_git` 参数按 Diff Hunk 窄化），非 Git 仓库回退到 `index_repo()`。
- **调用分类、Hunk 窄化与多资产联动**：`_get_call_name(..., preserve_dynamic_receiver=True)` 对字面量/链式表达式保留 `str.`/`<expr>.` 接收者标识，防止裸方法名误匹配；`_is_external_call` 将内置函数、`sys.stdlib_module_names`、标准库构造类型（`external_types`）、非仓库外部包及外部基类方法（如 `BaseModel.model_dump`）分流至 `external_calls`，并提供 `CodeGraph.get_resolution_metrics()` 统计仓库内调用解析率；`SymbolVisitor._prescan_class_attrs` 在类作用域内预收集跨方法 `self.<attr>` 属性类型（不依赖方法声明先后）。`analyze_impact(..., changed_lines=..., auto_narrow_from_git=False)` 支持按 Git Diff Hunk 精确窄化到变更符号，并输出 `focused_production_paths`、`focused_test_paths`、`upstream_dependencies` 与 `impacted_resources`（覆盖 `.json`、`.toml`、`.yml`/`.yaml`、`.html`、`.js`/`.ts` 路径引用、模块入口及 `/api/*` 端点关联）；`CodeGraph.index_docs()` 将活跃 OKF 文档挂载入图谱并与 `okf.validate_code_doc_consistency` / Step 8 联动校验一致性。

---

## 5. DFG 污点追踪与安全门禁 (`audit_ast_diff`)

在流水线 Step 8（确定性硬门禁）中，除了静态 AST 破坏性变更检测（删除公共 API、移除参数等），系统对每个变更文件现场重建过程内 DFG（不读取已存储的图），再执行污点可达性分析：

1. **污点源（Sources）**：只有函数参数（`arg.arg`）；环境变量、文件、网络等来源不在内；
2. **污点流向图（Adjacency Flow）**：按 `def_use` 和 `param_pass` 边构建邻接表，变量按名字连接，不区分所在函数；
3. **敏感下沉点（Sinks）**：监控危险调用点（`call:eval`、`call:exec`、`call:os.system`、`call:subprocess.*` 等）。

若发现变量通过赋值链条可达危险函数，审计器将立即阻断并生成拦截报告：
```text
检测到污点变量 `req_data` 流入危险函数 `call:eval@3` (line 3)
```

**覆盖范围与隔离语义（2026-11-27 对照 Issue #3/#6 与源码核实）**：
- 污点追踪按**顶层函数 / 类方法独立作用域**构建与传播（排除 `self`/`cls`），避免不同函数同名形参通过文件级变量名互相串扰误报。
- `param_pass` 边覆盖独立表达式、赋值语句右侧以及 `return` 语句中的 sink 调用，并覆盖位置参数、关键字参数、`**`/`*args` 与 keyword-only 参数。
- 对非 shell 列表字面量 `subprocess.run([...])`（且非 `sh -c`/`cmd /c` 包装、非 `shell=True`）自动豁免，减少合法子进程调用误报。
- 审计器内部异常严格 fail-closed 向上抛出，由工作流门禁拦截发布（`ESCALATED`），不再静默忽略。

---

## 6. 现状与边界（2026-11-29 实测）

| 层 | 构建情况 | 读取方 |
|---|---|---|
| AST 符号表与资源依赖（定义、运行时导入、类型/别名/链式/跨方法 `self.<attr>` 绑定） | `sync_git`（默认，基于 commit 树跳过 `plugin/<bundle>` 与 `TYPE_CHECKING` 导入）/ `sync_working_tree` / `index_repo`；同步加载 `ResourceScanner` 非 Python 资产依赖 | 影响面分析（`suggested_allowed_paths`、`focused_allowed_paths`、`focused_production_paths`、`focused_test_paths`、`upstream_dependencies`、`impacted_resources`）、上下游骨架生成、调用方签名、解析率统计（`get_resolution_metrics`） |
| 过程内 CFG | 随 `FileCpg` 构建并分列入库 | 惰性按需加载（访问 `cfg_nodes`/`cfg_edges` 时从 `CpgStore.get_blob_flow` 解压） |
| 过程内 DFG | 同上（支持 `try`/`with`/`async for`/`match`、`if/else` 汇聚、嵌套闭包隔离） | 第 5 节的污点检查（按 `(var, def_line)` 作用域精准追踪）；`CodeGraph.trace_data_flow` |
| CAS 存储与提交快照 | `CpgStore` 默认启用（`.adk/cache/cpg_cache.db`，`SCHEMA_VERSION = 6`，AST/Flow 分列 + `cpg_resource_cache`） | `CodeGraph.sync_git`（命中 `get_commit_snapshot` 跳过 `git ls-tree`，命中 `last_edges_commit_oid` 跳过重复写边） |
| 跨文件边表（`cpg_edges`） | `_build_dependencies()` 通过 `CpgStore.replace_repo_edges` 持久化 `IMPORT` / `CALL` 并清理过期 blob 边 | `CpgStore.get_edges` 查询与回归测试 |

其他边界（能做什么 / 不能做什么）：

- **宽视图与聚焦视图并存**：`suggested_allowed_paths` 保持 1-hop/2-hop 文件级导入保守覆盖；`focused_allowed_paths` 支持结合 `changed_lines` / `auto_narrow_from_git` 按 Git Diff Hunk 窄化到变更符号（排除无关兄弟符号与仅 import 测试），同时提供 `focused_production_paths` / `focused_test_paths` 分区视图。
- **符号表采用模块限定主键 + 裸名多值索引与外部降噪**：`qualified_symbol_to_file` 以 `module:symbol` 为键精确定位，`symbol_to_files` 保留裸名到所有定义文件的映射。`SymbolVisitor` 支持单层 `var.method()`、导入别名 `as`、函数返回注解链式调用（`fn().method()`）与跨方法 `self.<attr>.method()` 类型推断；外部库、内置、`sys.stdlib_module_names` 及标准库构造类调用分流至 `external_calls`。
- **多语言与配置资产覆盖**：`packages/adk-flow-graph/src/adk_flow_graph/resource_graph.py` 覆盖 `.json`、`.toml`、`.yml`/`.yaml`、`.html` 及 `.js`/`.ts`/`.tsx` 的路径引用、Python entrypoint、ESM/CJS 导入边与 `/api/*` 端点关联（`impacted_resources`），`.md` 由 `index_docs()` 联动 OKF 挂载。
- **静态分析明确边界（不能做什么）**：
  1. **过程内 CFG/DFG 不跨函数合并**：`trace_data_flow()` 与 `audit_ast_diff` 的数据流仅在单个函数/方法体内追踪，不跨函数调用返回值或 `self.<attr>` 拼接过程间 DFG；
  2. **无注解动态表达式 `<expr>.*` 保守保留**：当接收者缺少类型注解或来自容器下标（如 `handlers[k].run()`）时，保留在 `unresolved_calls` 中不生成虚假 `CALL` 边（符号级查询可能漏掉此类调用方，需依赖文件级 `import` 兜底）；
  3. **`@classmethod` 的 `cls()` 保守保留**：工厂方法中的 `cls(...)` 保留为裸调用 `"cls"` 而不静态展开为具体子类 `__init__`；
  4. **纯静态快照**：不做运行时注入/猴子补丁分析，也不代替单元测试验收业务逻辑。

---

## 核实记录

2026-11-29（`HEAD = 204fb40`，`SCHEMA_VERSION = 6`）对照源码与干净清库重建实测核对（Windows，78 个索引 `.py` 文件、1,260 个定义、15 个去重非 Python 资源 Blob）：

- **性能与 CAS 分层**：Cold `sync_git()` **4,033.6 ms**；Warm `sync_git()`（100% CAS 命中 + `last_edges_commit_oid` 写边跳过 + CFG/DFG 全量惰性未解压）**74.2 ms**；Clean `sync_working_tree()` **138.4 ms**；SQLite 库体积 **2,208.0 KB**（其中 `ast_json_zlib` 仅 **155.9 KB**，`cpg_json_zlib` **478.8 KB**，`cpg_resource_cache` **1.9 KB**）。
- **边规模与解析率**：持久化 `cpg_edges` 共 **2,860** 条（`241 IMPORT + 2,619 CALL`），非 Python 跨资源链接 **14** 条（含 `/api/*` 端点与 `dashboard.py` ↔ 前端/配置联动）；`get_resolution_metrics()` 为 `internal_resolved=2,619`、`external_ignored=4,083`、`truly_unresolved=3,433`（`internal_resolution_rate=0.4327`）。
- **审计与门禁**：`scripts/deep_ast_audit.py` 聚焦视图（`focused+upstream`）Recall **100.0%**（`FN=[]`）、Precision **36.8%**；骨架提取 22 模块 **100%** 可编译/幂等/签名保留（压缩率 **69.0%**）；10 项对抗样例 **100.0% (10/10)**；`okf.validate_repo(check_code=True)` 通过（`valid=True, errors=[]`），全量 `pytest -q` **357 passed**。默认存储路径 `.adk/cache/cpg_cache.db` 见 `CodeGraph.__init__`（`packages/adk-flow-graph/src/adk_flow_graph/ast_graph.py`）。主包 `src/adk_dev_flow/ast_graph.py` 只做重新导出。
