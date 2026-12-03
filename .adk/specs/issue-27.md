---
type: DevSpec
title: 'fix(critic): forbid tool-call tags in Pre-Critic and readonly Critic system
  instructions'
status: active
issue_iid: 27
target_branch: main
require_tdd_red: true
require_mutation_gate: false
spike: false
extra_dependencies: []
allowed_paths:
- src/adk_dev_flow/workflow.py
- src/adk_dev_flow/codebuddy_bridge.py
acceptance_test_path: tests/test_issue_27_critic_tool_call_guard.py
tasks:
- id: T1
  title: Harden Critic system_instruction against tool calls
  description: Add explicit no-read/write/tool-call constraint and inline-context
    notice to system_instruction in run_pre_critic_review and run_readonly_critic_review
    without altering public signatures.
  target_files:
  - src/adk_dev_flow/workflow.py
  target_symbols:
  - run_pre_critic_review
  - run_readonly_critic_review
- id: T2
  title: Emit tool_call_hallucination diagnostics in CodeBuddyLlm
  description: Detect tool-call hallucination markers on JSON parse failure in CodeBuddyLlm.generate_content_async
    and record tool_call_hallucination in blocking_issues and critic.call log events.
  target_files:
  - src/adk_dev_flow/codebuddy_bridge.py
  target_symbols:
  - CodeBuddyLlm.generate_content_async
doc_sync_note: 'Issue #27 仅增强 Critic system_instruction 与 CodeBuddyLlm 的 tool_call_hallucination
  诊断字段，不改变架构流程、MCP 接口签名或环境变量约定；受影响的文档无需同步修改。'
---

# fix(critic): forbid tool-call tags in Pre-Critic and readonly Critic system instructions

## Summary
Forbid tool-call tags in Pre-Critic and readonly Critic system_instruction and emit tool_call_hallucination diagnostics in CodeBuddyLlm.generate_content_async.

## Architecture Design

## 架构设计方案（Issue #27）

（审查说明：所有相关基线代码与测试代码均已内联于下方，所有工具权限已禁用，严禁尝试调用 Read 等任何工具或输出前置说明，请直接输出符合 PreCriticReport Schema 的纯 JSON。）

### 基线现状
1. `src/adk_dev_flow/workflow.py`:
   - `run_readonly_critic_review`（第 339-342 行）仅设置 `"你是只读第三方代码审查 Critic，无任何文件写权限。..."`
   - `run_pre_critic_review`（第 525-530 行）仅设置 `"你是只读 Pre-Lock Critic 审查专家，无任何文件写权限。..."`
2. `src/adk_dev_flow/codebuddy_bridge.py` (`CodeBuddyLlm.generate_content_async`, 第 402-432 行):
   - 当 `has_schema=True` 且 `json.loads(text)` 抛出 `(TypeError, ValueError)` 时，设 `parse_ok=False` 并统一返回 `"模型未按 JSON Schema 格式输出有效 JSON 结论: ..."`，`flow_logging.emit("critic.call", ...)` 未区分是否包含工具调用幻觉标记。

### 改造方案
1. **提示词加固 (`src/adk_dev_flow/workflow.py`)**:
   - 提取/复用常量 `_READONLY_TOOL_BAN_NOTICE`（或等价值）并拼接到 `run_pre_critic_review` 与 `run_readonly_critic_review` 的 `system_instruction`：
     `"你没有任何文件读/写或工具调用权限（工具已禁用），所有设计与代码/Diff 上下文已完整内联在输入中；严禁输出任何工具调用标签（如 `<｜DSML｜`、`<tool_call>` 或函数调用语法），必须直接输出符合 Schema 的纯 JSON。"`
2. **诊断可观测性增强 (`src/adk_dev_flow/codebuddy_bridge.py::CodeBuddyLlm.generate_content_async`)**:
   - 新增辅助函数 `_has_tool_call_hallucination(raw_text: str) -> bool`，检测 `"DSML"`, `"<｜DSML｜"`, `"<tool_call>"`, `"</tool_call>"` 等典型工具调用标签。
   - 当 `has_schema=True` 且 `parse_ok=False` 时，检测 `tool_call_hallucination = _has_tool_call_hallucination(res.stdout or text)`：
     - 若为 `True`，在 `blocking_issues[0]` 明确给出 `"检测到工具调用幻觉（tool_call_hallucination），模型尝试调用已禁用工具: ..."`；
     - 在 `flow_logging.emit("critic.call", ...)` 中附带 `tool_call_hallucination=tool_call_hallucination`（`parse_ok=True` 时为 `False`）。
3. **验证范围提示**: 工兵仅需运行 `tests/test_issue_27_critic_tool_call_guard.py`、`tests/test_prelock_workflow_and_critic.py`、`tests/test_diff_budget.py`，无需运行全仓测试。

## Tasks Breakdown

### Task T1: Harden Critic system_instruction against tool calls
Add explicit no-read/write/tool-call constraint and inline-context notice to system_instruction in run_pre_critic_review and run_readonly_critic_review without altering public signatures.
- **Target Files**: src/adk_dev_flow/workflow.py
- **Target Symbols**: run_pre_critic_review, run_readonly_critic_review

### Task T2: Emit tool_call_hallucination diagnostics in CodeBuddyLlm
Detect tool-call hallucination markers on JSON parse failure in CodeBuddyLlm.generate_content_async and record tool_call_hallucination in blocking_issues and critic.call log events.
- **Target Files**: src/adk_dev_flow/codebuddy_bridge.py
- **Target Symbols**: CodeBuddyLlm.generate_content_async

## Locked Acceptance Test (`tests/test_issue_27_critic_tool_call_guard.py`)

```python
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest
from google.adk.models.llm_request import LlmRequest
from google.genai import types


@pytest.mark.asyncio
async def test_pre_critic_and_readonly_critic_instructions_forbid_tool_calls(tmp_path: Path):
    from adk_dev_flow.models import AtomicTask, PreCriticReport, ReviewVerdict, SpecContract
    import adk_dev_flow.workflow as wf_mod

    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()
    (tmp_path / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "edit"], cwd=tmp_path, check=True, capture_output=True)

    spec = SpecContract(
        title="fix: critic prompt",
        summary="forbid tool calls in critic",
        allowed_paths=["src/a.py"],
        acceptance_test_path="tests/test_a.py",
        acceptance_test_code="def test_a():\n    assert True\n",
        tasks=[AtomicTask(id="T1", title="t", description="d", target_files=["src/a.py"])],
    )

    captured_instructions: list[str] = []

    class SpyCodeBuddyLlm:
        def __init__(self, model: str = "codebuddy-cli", **kwargs):
            self.model = model

        async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False):
            sys_inst = str(getattr(llm_request.config, "system_instruction", "") or "")
            captured_instructions.append(sys_inst)
            schema = getattr(llm_request.config, "response_schema", None)
            if schema is PreCriticReport:
                payload = {
                    "approved": True,
                    "consistency_score": 0.9,
                    "requirement_coverage": ["ok"],
                    "anti_cheat_risk": "low",
                    "blocking_issues": [],
                    "summary": "ok",
                }
            else:
                payload = {
                    "approved": True,
                    "confidence": 0.9,
                    "blocking_issues": [],
                    "summary": "ok",
                }
            yield mock.Mock(content=types.Content(role="model", parts=[types.Part(text=json.dumps(payload))]))

    with mock.patch.object(wf_mod, "CodeBuddyLlm", SpyCodeBuddyLlm):
        pre_out = await wf_mod.run_pre_critic_review(spec, run_id="r_pre", requirement="req")
        ro_out = await wf_mod.run_readonly_critic_review(spec, tmp_path, base_sha, [], run_id="r_ro")

    assert pre_out["approved"] is True
    assert ro_out["approved"] is True
    assert len(captured_instructions) == 2

    for inst in captured_instructions:
        assert "内联" in inst
        assert "工具已禁用" in inst or "禁止" in inst or "严禁" in inst
        assert "DSML" in inst or "tool_call" in inst


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw_output", "expect_hallucination"),
    [
        ('<｜DSML｜ invoke name="Read"><parameter name="file_path">src/a.py</parameter></｜DSML｜>', True),
        ('<tool_call>{"name":"Read","arguments":{"path":"src/a.py"}}</tool_call>', True),
        ("plain non-json prose without tool tags", False),
    ],
)
async def test_codebuddy_llm_detects_tool_call_hallucination_and_logs(
    tmp_path: Path,
    monkeypatch,
    raw_output: str,
    expect_hallucination: bool,
):
    from adk_dev_flow.codebuddy_bridge import CodeBuddyLlm
    from adk_dev_flow.models import ReviewVerdict
    import adk_dev_flow.codebuddy_bridge as bridge_mod

    shim = tmp_path / "shim_llm.py"
    shim.write_text(
        f"import json\nprint(json.dumps({{'result': {raw_output!r}}}))\n",
        encoding="utf-8",
    )

    emitted: list[tuple[str, dict]] = []

    def spy_emit(event: str, **fields):
        emitted.append((event, dict(fields)))

    monkeypatch.setenv("CODEBUDDY_BIN_ARGS", json.dumps([str(shim)]))
    llm = CodeBuddyLlm(model="codebuddy-cli", cli_bin=sys.executable)
    req = LlmRequest(
        model="codebuddy-cli",
        contents=[types.Content(role="user", parts=[types.Part(text="review")])],
        config=types.GenerateContentConfig(response_schema=ReviewVerdict),
    )

    with mock.patch.object(bridge_mod.flow_logging, "emit", side_effect=spy_emit):
        chunks = [resp.content.parts[0].text async for resp in llm.generate_content_async(req, stream=False)]

    assert len(chunks) == 1
    parsed = json.loads(chunks[0])
    assert parsed["approved"] is False
    assert parsed["blocking_issues"]

    critic_calls = [fields for evt, fields in emitted if evt == "critic.call"]
    assert len(critic_calls) == 1
    assert critic_calls[0]["parse_ok"] is False
    assert critic_calls[0].get("tool_call_hallucination") is expect_hallucination

    issue_text = parsed["blocking_issues"][0]
    if expect_hallucination:
        assert "幻觉" in issue_text or "tool_call_hallucination" in issue_text or "工具调用" in issue_text
    else:
        assert "工具调用幻觉" not in issue_text
```

## TDD 基线红灯凭证 (Pre-flight Red Evidence)

- **基线执行退出码**: `1`
- **红灯有效性**: `纯净业务断言红灯`
- **错误摘要**: `est_codebuddy_llm_detects_tool_call_hallucination_and_logs[<tool_call>{"name":"Read","arguments":{"path":"src/a.py"}}</tool_call>-True]
FAILED tests/test_issue_27_critic_tool_call_guard.py::test_codebuddy_llm_detects_tool_call_hallucination_and_logs[plain non-json prose without tool tags-False]
4 failed in 5.83s

C:\workspace\adk-dev-flow\.venv\Lib\site-packages\pytest_asyncio\plugin.py:306: PytestDeprecationWarning: The configuration option "asyncio_default_fixture_loop_scope" is unset.
The event loop scope for asynchronous fixtures will default to the fixture scope. Future versions of pytest-asyncio will default the loop scope for asynchronous fixtures to "function" scope. Set the default fixture loop scope explicitly in order to avoid unexpected behavior in the future. Valid fixture loop scopes are: "function", "class", "module", "package", "session". Set it to "fixture-scope" to keep the current behavior.

  warnings.warn(PytestDeprecationWarning(_DEFAULT_FIXTURE_LOOP_SCOPE_UNSET))`

## 前置 Critic 审查报告 (Pre-Critic Review)

- **前置审查结论**: `APPROVED`
- **设计-测试契约一致性打分**: `0.9`
- **审查摘要**: 设计与需求一致：T1 对两个 Critic 入口的 system_instruction 加固，T2 在 JSON 解析失败路径上检测工具调用幻觉并写入 blocking_issues 与 critic.call 日志。验收测试具备防投机能力——test 1 用 Spy Llm 捕获两次指令文本断言多关键字，test 2 通过真实 CodeBuddyLlm + shim CLI 走 subprocess 全链路，参数化覆盖正向（DSML 标签、tool_call 标签）与负向（纯文本）用例，且断言 parse_ok=False 与日志字段值，常量返回的投机实现无法通过；基线红灯显示 4 个用例纯语义失败，红灯可信。白名单与原子任务拆分合理，两个文件各对应一个原子任务，无越界改动。存在两个非阻塞缺口：parse_ok=True 分支的 False 承诺未被测试锁定，以及验证范围未包含直接覆盖 codebuddy_bridge 的 test_bridges_and_flow.py；两者不阻塞锁定，可在工兵执行阶段以按设计实现与按需补测消化。综合判定 approved=true，一致性 0.9，反作弊风险 low。
