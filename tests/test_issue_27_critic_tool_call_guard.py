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
async def test_pre_critic_and_readonly_critic_instructions_forbid_tool_calls(tmp_path: Path, monkeypatch):
    from adk_dev_flow.models import AtomicTask, PreCriticReport, ReviewVerdict, SpecContract
    import adk_dev_flow.workflow as wf_mod

    monkeypatch.setenv("ADK_WORKER_PROVIDER", "codebuddy")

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
