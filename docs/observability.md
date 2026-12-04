---
type: ArchitectureDoc
title: 'dev flow 结构化运行日志（observability）'
status: active
component: logging
date: '2026-12-03'
code_refs:
  - src/adk_dev_flow/flow_logging.py
  - src/adk_dev_flow/flow_log_adapters.py
  - src/adk_dev_flow/workflow.py
  - src/adk_dev_flow/codebuddy_bridge.py
  - src/adk_dev_flow/mcp_server.py
  - packages/adk-flow-core/src/adk_flow_core/state_store.py
  - packages/adk-flow-sandbox/src/adk_flow_sandbox/subproc.py
---

# dev flow 结构化运行日志

目标：一次 run（尤其 ESCALATED 熔断 run）结束后，不需要人肉重放就能回答——
工兵每轮到底做了什么、门禁为什么这样裁决、谁在何时改了状态、哪条命令失败、
节点为什么崩。

## 动机与前因

- 修复前全仓 0 处 `import logging`；诊断只靠 `attempt_logs` 与每次被覆盖的
  `runs.last_error_log`。
- `execute_workflow_run` 曾把 ADK 工作流的全部 Event 直接 `pass` 丢弃；节点异常
  只存 `repr(exc)`，traceback 走 stderr（MCP 服务器由 pythonw 启动，去向不可控）。
- worker 原始转录（全部轮次与工具调用）被丢弃（真实案例：run 558a138f54eb 三轮
  零改动熔断，无法确证每轮做了什么）；Pre-Critic 的 prompt 与原始回复同样丢弃。
- issue #12 的「迟到写入者复活终态」问题需要状态变更历史才能审计。

## 架构

```
埋点                                            传输                     落盘
主包各模块 ───────────────┐
core.StateStore / sandbox.subproc ─┼─ stdlib logging ─┬→ JsonlHandler ─→ .adk/logs/runs/<run_id>/events.jsonl
ADK 内部 (google_adk.*) ─────────────┤  前缀 adk_flow.*    │  contextvar 携带 run 上下文 ├→ runs/<run_id>/artifacts/（大块原始材料）
FlowLogPlugin (ADK BasePlugin) ──────┤  前缀 google_adk.*  │                           └→ .adk/logs/server.jsonl（无 run 上下文）
FlowToolLogMiddleware (FastMCP) ─────┘                    └→ stderr 人类可读流（仅 TTY 或显式开启）
```

- 库只发 stdlib log（`adk_flow.core.state_store` / `adk_flow.sandbox.subproc`），
  应用层配 sink——core/sandbox 不引入包间依赖。
- `FlowLogPlugin` 经 `App(name, root_agent, plugins=[...])` 注册（`Runner(plugins=)`
  自 ADK 2.14.1 起弃用）。
- `FlowToolLogMiddleware` 经 FastMCP `Middleware.on_call_tool` 注册；参数带 run_id
  时整个工具调用在 run 上下文内执行。

## 铁律

1. **fail-open**：任何日志故障不得改变流水线结果。插件每个回调自带 try/except
   （实测：PluginManager 会把插件异常转 RuntimeError 打断 run）；sink 写失败即
   熔断停用并计 `dropped`，丢失量对 `flow_status.log_health` 可见。
2. **stdout 零写入**：MCP 走 stdio，stdout 是 JSON-RPC 协议通道；sink 只有文件
   与（可选）stderr。
3. **逐条落盘**：每条记录打开-追加-关闭（不缓存句柄），写完即入内核页缓存，
   进程崩溃不丢已发生记录；也不长期持锁（Windows 保留清理、临时目录回收不受阻）。
4. **有界**：单字段摘录 INFO 2000 / DEBUG 20000 字符（超限标 `_truncated` /
   `_original_len`）；单 run events.jsonl 软上限 20 MB（超出只写 WARNING+）；
   artifacts 上限 100 MB / run；server.jsonl 10 MB 轮转。
5. **脱敏**（写盘前执行）：环境变量中的已知密钥值按字面替换（`*_TOKEN` /
   `*_SECRET` / `*_PASSWORD` / `*_API_KEY` / `GITHUB_TOKEN` / `GITLAB_TOKEN`，
   例外 `ADK_WORKER_TOKEN`——它装的是 run_id）；敏感键名（规则借自 ADK
   debug_logging_plugin）；自由文本里的 URL userinfo、`Authorization: Bearer`、
   `glpat-` / `ghp_` / `github_pat_` / `AKIA` / `sk-` / `xox[baprs]-` 前缀与私钥块。

## 事件清单

| event | 埋点 | 关键字段 |
|---|---|---|
| `server.start` | `FlowService.__init__` | pid、recovered_runs、log_health |
| `tool.call` | FastMCP 中间件 | tool、args、duration_ms、ok/error。**降噪（issue #29）**：只读轮询工具（`flow_status`/`flow_active_runs`/`flow_logs`/`flow_list`）的健康调用降为 DEBUG——仅 `ADK_LOG_LEVEL=DEBUG` 时落盘；调用失败与全部写操作工具在 INFO 下 100% 记录 |
| `run.start` | 两个 workflow 入口 | session_id、attempt、human_hint、config 快照 |
| `node.end` / `node.error` | `FlowLogPlugin.on_event_callback` | node_path、输出摘要、error_code/message |
| `run.crash` | `execute_workflow_run` except | 完整 traceback |
| `run.cancelled` / `run.task_error` | `_register_task` done 回调 | elapsed_sec / traceback |
| `run.abort_event` / `run.end` | FlowLogPlugin | 取消信号事件 / 正常收尾 |
| `status.transition` | `StateStore.transition_run` 与带 status 的 `update_run` | from/to、expected、CAS 是否命中、调用方函数名 |
| `subprocess.end` | `run_subprocess_safe` / `_sync` | argv、cwd、超时、退出码、耗时、输出摘录、env_delta |
| `worker.round.start` / `worker.round` | `run_codebuddy_worker` | model、max_turns、timeout、耗时、outcome、artifacts 路径 |
| `critic.call.start` / `critic.call` | `CodeBuddyLlm.generate_content_async` | model、parse_ok、耗时、artifacts 路径 |
| `verify.round` | `verify_python_node` 收尾 | outcome、audit_ok、zero_change、各 exit 码、err_sig |
| `gate.decision` | 四个路由 return | route、reason（zero_change / repeated_same_error / max_retries）、err_sig |
| `adk.log` 类 | `google_adk` logger | ADK 内部告警与节点异常栈（traceback 完整） |

## 记录格式与目录

```
.adk/logs/
├── server.jsonl                     # 无 run 上下文的记录（tool.call 无 run_id、server.start、ADK 告警）
├── server.jsonl.1                   # 轮转备份
└── runs/<run_id>/
    ├── events.jsonl                 # 单行 JSON：v/ts/seq/pid/level/event/run_id/attempt/node/phase/logger/data/exc
    └── artifacts/                   # 大块原始材料（worker prompt/stdout/stderr、critic prompt/response、verify combined_err）
```

`.adk/` 已被 `.gitignore` 忽略，不进 worktree 审计与交付。

## 配置（经现有 load_project_config 机制）

| 变量 | 默认 | 说明 |
|---|---|---|
| `ADK_LOG_LEVEL` | `INFO` | `DEBUG`（含 `google_adk.workflow` 节点 DEBUG 日志与长摘录）/ `INFO` / `WARNING` / `OFF` |
| `ADK_LOG_DIR` | `<repo>/.adk/logs` | |
| `ADK_LOG_STDERR` | `auto` | 仅 TTY 或显式 `1` 时挂人类可读 stderr 流 |
| `ADK_LOG_RETENTION_DAYS` | `30` | run 目录保留天数，`0` 不清理；仅在服务启动时扫描 |

## 读取方式

- **agent 自助**：`flow_logs(run_id, limit=50, event=None, level=None, grep=None,
  format="json"|"timeline")`；`flow_status` 返回 `log_dir` 与 `log_health`
  （dropped 计数）。
- **人工**：`tail -F .adk/logs/runs/<run_id>/events.jsonl`，或
  `jq -r 'select(.event=="gate.decision") | [.ts,.data.route,.data.reason] | @tsv'
  events.jsonl`。
- 排查一个 ESCALATED run 的建议顺序：`flow_status` →
  `flow_logs(run_id, event="gate.decision")` →
  `flow_logs(run_id, event="worker.round")` → 对应 artifacts 原始材料 →
  `flow_logs(run_id, level="ERROR")`。

## ADK 可复用能力评估结论（2026-12-03 实测）

| 能力 | 结论 |
|---|---|
| `google_adk.*` logger 命名空间 | 复用：挂 handler 即收全量；节点 DEBUG 日志与异常栈都在 |
| `BasePlugin` 回调 | 复用：FunctionNode 工作流逐节点触发，带 node path 与 output |
| `DebugLoggingPlugin` | 不用：攒到 after_run 才落盘，异常与外部取消路径 100% 丢数据（实测） |
| `LoggingPlugin` | 不用：`print()` 写 stdout，会污染 MCP stdio 协议流（实测 1455 字节） |
| `setup_adk_logger` / `log_to_tmp_folder` | 不用：改 root / 清空 root handlers，不适合常驻 MCP 进程 |
| OTel tracing / `AutoTracingPlugin` | 二期再议：全局 provider 只能设一次；monkey-patch 对确定性流水线与测试桩有风险 |

## 裁判与变异验证（issue #19）

| 裁判 | 证明的断言 | 变异（故意改坏） | 结果 |
|---|---|---|---|
| `purity` | stdout 写入字节为 0 | 文件 sink 换成 `print` | killed |
| `fail_open` | sink 抛 OSError 不上抛、终态不变、dropped 可见 | 去掉熔断 | killed |
| `isolation` | 并发 run 各自落各自文件 | 去掉 contextvar 绑定 | killed |
| `redact` | 密钥/私钥/Bearer/URL userinfo 不落盘 | 去掉脱敏 | killed |
| `crash` | 崩溃前 node.error + traceback 已在盘上 | 攒到 run 结束再写 | killed |
| `plugin_raises` | 插件内部故障不改变 run 终态 | 去掉插件回调 try/except | killed |
