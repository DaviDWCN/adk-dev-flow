from __future__ import annotations

import json
import logging
import os
import re
import shutil
import socket
import time
from collections.abc import AsyncGenerator, Mapping, Sequence
from pathlib import Path
from typing import Any

from google.adk.models import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from pydantic import BaseModel

from adk_dev_flow import flow_logging
from adk_dev_flow.subproc import run_subprocess_safe
from adk_dev_flow.worktree_utils import build_worktree_subproc_env, strip_markdown_code_fence

_GEMINI_TYPE_MAP: dict[str, str] = {
    "OBJECT": "object",
    "ARRAY": "array",
    "STRING": "string",
    "INTEGER": "integer",
    "NUMBER": "number",
    "BOOLEAN": "boolean",
    "NULL": "null",
}


def _normalize_schema_node(node: Any) -> Any:
    """Recursively convert Gemini Schema uppercase types into standard JSON Schema."""
    if isinstance(node, list):
        return [_normalize_schema_node(item) for item in node]
    if not isinstance(node, dict):
        return node

    out: dict[str, Any] = {}
    nullable = False
    for k, v in node.items():
        if v is None:
            continue
        if k == "nullable":
            nullable = bool(v)
            continue
        if k == "type" and isinstance(v, str):
            out[k] = _GEMINI_TYPE_MAP.get(v.upper(), v.lower())
        elif k == "properties" and isinstance(v, dict):
            out[k] = {prop_k: _normalize_schema_node(prop_v) for prop_k, prop_v in v.items()}
        elif k in ("items", "additionalProperties", "additional_properties"):
            target_key = "additionalProperties" if k == "additional_properties" else k
            out[target_key] = _normalize_schema_node(v)
        elif k in ("any_of", "anyOf"):
            out["anyOf"] = _normalize_schema_node(v)
        else:
            out[k] = _normalize_schema_node(v)

    if nullable and "type" in out and isinstance(out["type"], str):
        out["type"] = [out["type"], "null"]
    return out


def schema_to_json_schema(schema_obj: Any) -> dict[str, Any] | None:
    """Convert Pydantic BaseModel class/instance, dict, or google.genai.types.Schema to JSON Schema."""
    if schema_obj is None:
        return None
    if isinstance(schema_obj, type) and issubclass(schema_obj, BaseModel):
        return schema_obj.model_json_schema()
    if isinstance(schema_obj, dict):
        return _normalize_schema_node(schema_obj)
    if hasattr(schema_obj, "model_json_schema") and isinstance(schema_obj, type):
        return schema_obj.model_json_schema()
    if hasattr(schema_obj, "model_dump") and callable(schema_obj.model_dump):
        # Instance of google.genai.types.Schema or BaseModel
        raw = schema_obj.model_dump(exclude_none=True, mode="json")
        if isinstance(raw, dict):
            return _normalize_schema_node(raw)
    return None


_EXAMPLE_PLACEHOLDERS: dict[str, Any] = {
    "boolean": False,
    "integer": 0,
    "number": 0.0,
    "string": "...",
    "object": {},
}


def _example_value_for_schema(prop: Any) -> Any:
    """Build a concise placeholder value for a JSON Schema property node."""
    if not isinstance(prop, dict):
        return "..."
    prop_type = prop.get("type")
    if isinstance(prop_type, list):
        non_null = [t for t in prop_type if t != "null"]
        prop_type = non_null[0] if non_null else "string"
    if prop_type == "array":
        items = prop.get("items")
        return [_example_value_for_schema(items)]
    if prop_type in _EXAMPLE_PLACEHOLDERS:
        return _EXAMPLE_PLACEHOLDERS[prop_type]
    if "enum" in prop and isinstance(prop["enum"], list) and prop["enum"]:
        return prop["enum"][0]
    return "..."


def _format_schema_prompt(json_schema: dict[str, Any]) -> str:
    """Format a flat JSON instance instruction so CLI models do not echo the JSON Schema itself."""
    properties = json_schema.get("properties")
    if not isinstance(properties, dict) or not properties:
        desc = json_schema.get("description")
        desc_line = f"（用途：{desc}）" if desc else ""
        return (
            f"\n\n【输出格式要求】请严格只输出一个扁平的纯 JSON 对象{desc_line}，"
            "不得包含 Markdown 标记或额外解释。"
        )

    required = set(json_schema.get("required") or ())
    example_obj: dict[str, Any] = {}
    field_lines: list[str] = []
    for name, prop in properties.items():
        example_obj[name] = _example_value_for_schema(prop)
        if not isinstance(prop, dict):
            continue
        p_type = prop.get("type", "any")
        constraints: list[str] = [str(p_type)]
        if name in required:
            constraints.append("必填")
        if "minimum" in prop or "maximum" in prop:
            lo = prop.get("minimum", "-inf")
            hi = prop.get("maximum", "+inf")
            constraints.append(f"范围 {lo}..{hi}")
        if "enum" in prop:
            constraints.append(f"可选值 {prop['enum']}")
        p_desc = prop.get("description") or prop.get("title") or ""
        suffix = f"：{p_desc}" if p_desc else ""
        field_lines.append(f"- `{name}` ({', '.join(constraints)}){suffix}")

    fields_section = "\n".join(field_lines)
    return (
        "\n\n【输出格式要求】请直接输出一个扁平的纯 JSON 实例对象（禁止包含 Markdown 代码块或额外解释，"
        "严禁原样返回 JSON Schema 的 `properties`/`title`/`type` 包装结构）。\n"
        f"输出结构示例（保留下列顶层字段名并填入真实结果）：\n"
        f"{json.dumps(example_obj, ensure_ascii=False)}\n"
        f"字段说明：\n{fields_section}"
    )


def _unwrap_schema_instance_payload(
    payload: Any,
    json_schema: dict[str, Any] | None = None,
) -> Any:
    """Recover flat instance fields when an LLM wraps values inside echoed schema `properties`."""
    if not isinstance(payload, dict):
        return payload
    props = payload.get("properties")
    if not isinstance(props, dict) or not props:
        return payload

    expected_keys = (
        set(json_schema["properties"].keys())
        if isinstance(json_schema, dict) and isinstance(json_schema.get("properties"), dict)
        else set()
    )
    if expected_keys and (expected_keys & set(payload.keys())):
        return payload

    extracted: dict[str, Any] = {}
    for key, val in props.items():
        if isinstance(val, dict):
            if "value" in val:
                extracted[key] = val["value"]
        elif not expected_keys or key in expected_keys:
            extracted[key] = val

    return extracted if extracted else payload


def _extract_json_substring(text: str) -> str:
    # Tool-call hallucination (e.g. a fake Read invocation) carries JSON-ish
    # arguments; slicing them out would parse as JSON and hide the tag, so the
    # raw text is preserved for the caller's hallucination detection.
    if _has_tool_call_hallucination(text):
        return text.strip()
    cleaned = strip_markdown_code_fence(text.strip())
    try:
        json.loads(cleaned)
        return cleaned
    except json.JSONDecodeError:
        pass

    m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", cleaned, re.IGNORECASE)
    if m:
        try:
            candidate = m.group(1).strip()
            json.loads(candidate)
            return candidate
        except json.JSONDecodeError:
            pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        candidate = cleaned[start : end + 1].strip()
        try:
            json.loads(candidate)
            return candidate
        except json.JSONDecodeError:
            pass

    # Mixed "前置解释 + 末尾 JSON" output (issue #28): prefer the LAST valid
    # dict object — the worker receipt is conventionally the final one, while
    # earlier dicts are usually format examples quoted in the prose.
    decoder = json.JSONDecoder()
    last_valid: str | None = None
    pos = cleaned.find("{")
    while pos != -1:
        try:
            obj, obj_end = decoder.raw_decode(cleaned, pos)
            if isinstance(obj, dict):
                last_valid = cleaned[pos:obj_end]
        except json.JSONDecodeError:
            pass
        pos = cleaned.find("{", pos + 1)

    if last_valid is not None:
        return last_valid
    return cleaned


def extract_cli_text(raw_stdout: str) -> str:
    """Extract structured_output or result text from CodeBuddy CLI JSON output."""
    raw = raw_stdout.strip()
    if not raw:
        return ""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return _extract_json_substring(raw)

    if isinstance(data, list) and data:
        for item in reversed(data):
            if isinstance(item, dict) and item.get("type") == "result":
                if item.get("result") is not None:
                    val = item["result"]
                    return _extract_json_substring(val) if isinstance(val, str) else json.dumps(val, ensure_ascii=False)
            elif isinstance(item, dict) and item.get("type") == "message" and item.get("role") == "assistant":
                for part in item.get("content", []):
                    if isinstance(part, dict) and part.get("type") == "output_text":
                        return _extract_json_substring(part.get("text", ""))

    if isinstance(data, dict):
        if data.get("structured_output") is not None:
            val = data["structured_output"]
            return _extract_json_substring(val) if isinstance(val, str) else json.dumps(val, ensure_ascii=False)
        if data.get("result") is not None:
            val = data["result"]
            if isinstance(val, str):
                return _extract_json_substring(val)
            return json.dumps(val, ensure_ascii=False)
    return _extract_json_substring(raw)


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def extract_cli_usage(raw_stdout: str) -> dict[str, Any]:
    """Extract normalized token/cost usage telemetry from CodeBuddy CLI JSON output."""
    raw = (raw_stdout or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}

    target: dict[str, Any] | None = None
    if isinstance(data, list):
        for item in reversed(data):
            if isinstance(item, dict) and (item.get("type") == "result" or "usage" in item):
                target = item
                break
    elif isinstance(data, dict):
        target = data

    if not isinstance(target, dict):
        return {}

    usage_block = target.get("usage") if isinstance(target.get("usage"), dict) else {}
    in_tok = _as_int(usage_block.get("input_tokens") if "input_tokens" in usage_block else usage_block.get("prompt_tokens"))
    out_tok = _as_int(usage_block.get("output_tokens") if "output_tokens" in usage_block else usage_block.get("completion_tokens"))
    cached = _as_int(
        usage_block.get("cached_tokens")
        if "cached_tokens" in usage_block
        else usage_block.get("cache_read_input_tokens")
    )
    total_tok = _as_int(usage_block.get("total_tokens"))
    if total_tok is None and (in_tok is not None or out_tok is not None):
        total_tok = (in_tok or 0) + (out_tok or 0)

    cost_usd = _as_float(
        target.get("total_cost_usd")
        if target.get("total_cost_usd") is not None
        else target.get("cost_usd", usage_block.get("cost_usd"))
    )
    num_turns = _as_int(target.get("num_turns"))

    out: dict[str, Any] = {}
    if in_tok is not None:
        out["input_tokens"] = in_tok
    if out_tok is not None:
        out["output_tokens"] = out_tok
    if cached is not None:
        out["cached_tokens"] = cached
    if total_tok is not None:
        out["total_tokens"] = total_tok
    if cost_usd is not None:
        out["cost_usd"] = round(cost_usd, 6)
    if num_turns is not None:
        out["num_turns"] = num_turns
    return out


def _parse_json_list_env(var_name: str, default: list[str]) -> list[str]:
    raw = os.environ.get(var_name)
    if raw is None or not raw.strip():
        return list(default)
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(x) for x in parsed]
    except json.JSONDecodeError:
        pass
    return list(default)


_TOOL_CALL_TAG_RE = re.compile(
    r"<\|[^|>]*DSML[^|>]*\|>|<[｜/]*DSML[^>]*>|<tool_call>|</tool_call>|<function_call>|</function_call>",
    re.IGNORECASE,
)


def _unescape_json_text(raw_text: str) -> str | None:
    r"""Return JSON-unescaped text (\uXXXX decoded), or None when not JSON."""
    try:
        decoded = json.loads(raw_text)
    except (TypeError, ValueError):
        return None
    if isinstance(decoded, str):
        return decoded
    return json.dumps(decoded, ensure_ascii=False)


def _has_tool_call_hallucination(raw_text: str) -> bool:
    """True when the raw model output contains tool-call tags for disabled tools."""
    if not raw_text:
        return False
    candidates = [raw_text]
    unescaped = _unescape_json_text(raw_text)
    if unescaped is not None:
        candidates.append(unescaped)
    return any(_TOOL_CALL_TAG_RE.search(c) is not None for c in candidates)


def _use_stdin_prompt() -> bool:
    val = os.environ.get("CODEBUDDY_USE_STDIN", "").strip().lower()
    if val in ("1", "true", "yes"):
        return True
    if val in ("0", "false", "no"):
        return False
    # On Windows, default to True to prevent cmd.exe 8,191-character CLI limit ("The command line is too long")
    return os.name == "nt"


class CodeBuddyLlm(BaseLlm):
    """Bridge local CodeBuddy CLI as a Google ADK BaseLlm provider (zero extra API keys)."""

    model: str = "codebuddy-cli"
    cli_bin: str = ""
    timeout_sec: int = 180

    @classmethod
    def supported_models(cls) -> list[str]:
        return [r"codebuddy.*"]

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        system_instruction_text = ""
        if llm_request.config and llm_request.config.system_instruction:
            sys_inst = llm_request.config.system_instruction
            if isinstance(sys_inst, str):
                system_instruction_text = sys_inst
            elif hasattr(sys_inst, "parts"):
                system_instruction_text = "\n".join(
                    p.text for p in sys_inst.parts if getattr(p, "text", None)
                )

        user_content_parts: list[str] = []
        for content in llm_request.contents or []:
            parts_txt = "\n".join(
                p.text for p in (content.parts or []) if getattr(p, "text", None)
            )
            if parts_txt:
                user_content_parts.append(parts_txt)

        prompt_body = "\n\n".join(user_content_parts) or "Review the code changes."

        has_schema = bool(
            llm_request.config and getattr(llm_request.config, "response_schema", None)
        )
        json_schema: dict[str, Any] | None = None
        schema_prompt = ""
        if has_schema:
            json_schema = schema_to_json_schema(llm_request.config.response_schema)
            if json_schema is not None:
                schema_prompt = _format_schema_prompt(json_schema)

        full_prompt = (
            f"【审查规约】\n{system_instruction_text}\n\n" if system_instruction_text else ""
        ) + f"【输入上下文】\n{prompt_body}{schema_prompt}"

        # issue #16: critic calls bypass ADK flows entirely (direct BaseLlm call
        # at workflow.py run_pre_critic_review), so plugin hooks never fire —
        # log the prompt and raw response here instead.
        critic_prompt_artifact = flow_logging.write_artifact("critic-prompt.txt", full_prompt)

        binary_name = self.cli_bin or os.environ.get("CODEBUDDY_BIN", "codebuddy")
        resolved_bin = shutil.which(binary_name) or binary_name

        cmd = _spawn_argv(
            resolved_bin,
            [
                "-y",
                "--permission-mode",
                "bypassPermissions",
                "--tools",
                "",
                "-p",
                "--max-turns",
                "1",
            ],
        )
        model_name = (
            self.model
            if (self.model and self.model not in ("codebuddy-cli", "codebuddy"))
            else (os.environ.get("ADK_CRITIC_MODEL") or os.environ.get("CODEBUDDY_MODEL"))
        )
        if model_name and model_name not in ("codebuddy-cli", "codebuddy"):
            cmd.extend(["--model", model_name])

        flow_logging.emit(
            "critic.call.start",
            model=model_name or self.model,
            has_schema=has_schema,
            timeout_sec=self.timeout_sec,
            prompt_len=len(full_prompt),
            prompt_artifact=critic_prompt_artifact or None,
        )
        started = time.perf_counter()

        cmd.extend(["--port", "0"])
        llm_env = sanitize_worker_env(os.environ)
        llm_env.pop("PORT", None)
        llm_env.pop("CODEBUDDY_PORT", None)

        try:
            res = await run_subprocess_safe(
                cmd,
                env=llm_env,
                timeout_sec=float(self.timeout_sec),
                stdin_text=full_prompt,
            )
            if res.timed_out:
                flow_logging.emit(
                    "critic.call",
                    level=logging.ERROR,
                    outcome="timeout",
                    duration_ms=(time.perf_counter() - started) * 1000,
                    stderr_tail=res.stderr[-2000:],
                )
                raise RuntimeError(f"CodeBuddyLlm 调用超时 ({self.timeout_sec}s): {res.stderr}")
            if res.returncode != 0:
                flow_logging.emit(
                    "critic.call",
                    level=logging.ERROR,
                    outcome="nonzero_exit",
                    returncode=res.returncode,
                    duration_ms=(time.perf_counter() - started) * 1000,
                    stderr_tail=res.stderr[-2000:],
                )
                raise RuntimeError(
                    f"CodeBuddyLlm 调用失败 (exit={res.returncode}): {res.stderr[:1000]}"
                )

            text = extract_cli_text(res.stdout) if has_schema else res.stdout
            parse_ok = True
            tool_call_hallucination = False
            if has_schema:
                try:
                    parsed_obj = json.loads(text)
                    unwrapped_obj = _unwrap_schema_instance_payload(parsed_obj, json_schema)
                    if unwrapped_obj is not parsed_obj:
                        text = json.dumps(unwrapped_obj, ensure_ascii=False)
                except (TypeError, ValueError):
                    parse_ok = False
                    tool_call_hallucination = _has_tool_call_hallucination(
                        res.stdout or text
                    ) or _has_tool_call_hallucination(text)
                    if tool_call_hallucination:
                        issue = (
                            "检测到工具调用幻觉（tool_call_hallucination），"
                            f"模型尝试调用已禁用工具: {text[:200]}"
                        )
                    else:
                        issue = f"模型未按 JSON Schema 格式输出有效 JSON 结论: {text[:200]}"
                    text = json.dumps(
                        {
                            "approved": False,
                            "blocking_issues": [issue],
                            "summary": text[:400] or "Critic 输出无法解析为 JSON",
                        },
                        ensure_ascii=False,
                    )

            usage = extract_cli_usage(res.stdout)
            response_artifact = flow_logging.write_artifact("critic-response.txt", res.stdout or "")
            flow_logging.emit(
                "critic.call",
                outcome="ok",
                parse_ok=parse_ok,
                tool_call_hallucination=tool_call_hallucination,
                duration_ms=(time.perf_counter() - started) * 1000,
                returncode=0,
                response_artifact=response_artifact or None,
                response_len=len(res.stdout or ""),
                **usage,
            )
            yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))
        except Exception as exc:
            if not isinstance(exc, RuntimeError):
                flow_logging.emit(
                    "critic.call",
                    level=logging.ERROR,
                    outcome="error",
                    error=repr(exc)[:300],
                    duration_ms=(time.perf_counter() - started) * 1000,
                    exc_info=exc,
                )
            raise


_MODEL_NAME_RE = re.compile(r"^[a-zA-Z0-9_.:/@-]+$")

_FORBIDDEN_WORKER_ENV_NAMES: frozenset[str] = frozenset(
    {
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "GH_ENTERPRISE_TOKEN",
        "GITLAB_TOKEN",
        "GL_TOKEN",
        "CI_JOB_TOKEN",
        "CI_REGISTRY_PASSWORD",
        "GIT_ASKPASS",
        "GIT_CONFIG_PARAMETERS",
        "NPM_TOKEN",
        "PYPI_API_TOKEN",
        "TWINE_PASSWORD",
        "DOCKER_PASSWORD",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "ANTIGRAVITY_CSRF_TOKEN",
    }
)
_SECRET_ENV_SUFFIXES: tuple[str, ...] = (
    "_TOKEN",
    "_SECRET",
    "_PASSWORD",
    "_API_KEY",
    "_PRIVATE_KEY",
    "_CREDENTIAL",
    "_CREDENTIALS",
)
_WORKER_ENV_EXEMPT_PREFIXES: tuple[str, ...] = ("CODEBUDDY_",)
_WORKER_ENV_EXEMPT_NAMES: frozenset[str] = frozenset({"ADK_WORKER_TOKEN"})


def sanitize_worker_env(
    base_env: Mapping[str, str] | None = None,
    *,
    extra_allow: Sequence[str] = (),
) -> dict[str, str]:
    """Return a copy of *base_env* stripped of Forge/CI/Cloud credentials.

    Preserves ``ADK_WORKER_TOKEN``, ``CODEBUDDY_*`` CLI configuration/auth keys,
    and any variable explicitly listed in ``ADK_WORKER_ENV_ALLOW`` or *extra_allow*.
    """
    src = os.environ if base_env is None else base_env
    raw_allow = str(src.get("ADK_WORKER_ENV_ALLOW") or "")
    allow_set = {
        item.strip().upper()
        for item in re.split(r"[,;\s]+", raw_allow)
        if item.strip()
    }
    allow_set.update(str(k).strip().upper() for k in extra_allow if str(k).strip())

    cleaned: dict[str, str] = {}
    for key, val in src.items():
        upper = key.upper()
        if upper in allow_set or upper in _WORKER_ENV_EXEMPT_NAMES:
            cleaned[key] = val
            continue
        if upper.startswith(_WORKER_ENV_EXEMPT_PREFIXES):
            cleaned[key] = val
            continue
        if upper in _FORBIDDEN_WORKER_ENV_NAMES or upper.endswith(_SECRET_ENV_SUFFIXES):
            continue
        cleaned[key] = val

    cleaned.pop("PORT", None)
    cleaned.pop("CODEBUDDY_PORT", None)
    # The worker must not be able to disable the commit gate, even via ADK_WORKER_ENV_ALLOW.
    for key in list(cleaned):
        if key.upper() == "ADK_FLOW_ENFORCE":
            cleaned.pop(key, None)
    return cleaned


def _worker_timeout(default: int = 300) -> int:
    """Worker timeout in seconds, overridable per project via ADK_WORKER_TIMEOUT."""
    raw = os.environ.get("ADK_WORKER_TIMEOUT", "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _free_port() -> int:
    """Return a currently free localhost TCP port for the CLI's HTTP server."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _spawn_argv(binary: str, args: list[str]) -> list[str]:
    """Build the argv used to launch the CodeBuddy CLI.

    ``CODEBUDDY_BIN_ARGS`` may carry extra leading arguments (for example the JS
    entry point when the CLI is launched through ``node``). Windows cannot
    CreateProcess an npm-style ``.cmd``/``.bat`` shim directly, so such shims
    have to be launched through ``cmd /c``.
    """
    argv = [binary, *_parse_json_list_env("CODEBUDDY_BIN_ARGS", []), *args]
    if os.name == "nt" and binary.lower().endswith((".cmd", ".bat")):
        return ["cmd", "/c", *argv]
    return argv


def validate_model_name(name: str | None) -> str | None:
    """Validate and sanitize model name.

    Returns None for default CLI models.
    Raises ValueError for names containing invalid/dangerous characters.
    """
    if not name:
        return None
    trimmed = name.strip()
    if not trimmed or trimmed in ("codebuddy-cli", "codebuddy", "default"):
        return None
    if not _MODEL_NAME_RE.match(trimmed):
        raise ValueError(f"非法的 Worker 模型名称: {name!r}（包含非法字符或命令注入模式）")
    return trimmed


def _ensure_monorepo_packages_src(worktree: Path, env: dict[str, str]) -> None:
    """Ensure ``packages/*/src`` of the worktree are on PYTHONPATH.

    Guards against a stale installed ``adk_flow_sandbox`` whose
    ``build_worktree_subproc_env`` predates monorepo support: without this,
    editable sub-packages resolve to main-repo sources instead of worktree
    edits.  Inserted right after ``worktree/src`` to keep the documented
    priority order (wt/src -> packages/*/src -> wt -> ...).
    """
    wt = Path(worktree).resolve()
    packages_dir = wt / "packages"
    if not packages_dir.is_dir():
        return
    pkg_srcs = [str(p.resolve()) for p in sorted(packages_dir.glob("*/src")) if p.is_dir()]
    if not pkg_srcs:
        return
    sep = ";" if os.name == "nt" else ":"
    parts = [p for p in env.get("PYTHONPATH", "").split(sep) if p]
    missing = [s for s in pkg_srcs if s not in parts]
    if not missing:
        return
    wt_src = str((wt / "src").resolve())
    try:
        idx = parts.index(wt_src) + 1
    except ValueError:
        idx = 0
    parts[idx:idx] = missing
    env["PYTHONPATH"] = sep.join(parts)


async def run_codebuddy_worker(
    worktree: Path,
    prompt: str,
    run_id: str,
    allowed_paths: list[str],
    locked_tests: list[str],
    max_turns: int = 15,
    timeout_sec: int | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Spawn an isolated, stateless Headless CodeBuddy worker inside a Git Worktree."""
    if timeout_sec is None:
        timeout_sec = _worker_timeout()
    env = sanitize_worker_env(os.environ)
    env["ADK_WORKER_TOKEN"] = run_id
    env["ADK_ALLOWED_PATHS"] = json.dumps(allowed_paths, ensure_ascii=False)
    env["ADK_LOCKED_TESTS"] = json.dumps(locked_tests, ensure_ascii=False)
    env["CODEBUDDY_IS_SANDBOX"] = "1"
    # Prioritize worktree sources (incl. monorepo packages/*/src) in PYTHONPATH
    # so editable installs resolve worktree edits over main-repo stale sources.
    env = build_worktree_subproc_env(worktree, env)
    _ensure_monorepo_packages_src(worktree, env)

    binary_name = os.environ.get("CODEBUDDY_BIN", "codebuddy")
    resolved_bin = shutil.which(binary_name) or binary_name
    extra_args = _parse_json_list_env("CODEBUDDY_WORKER_EXTRA_ARGS", [])
    use_stdin = _use_stdin_prompt()

    worker_model = (
        model
        or os.environ.get("ADK_WORKER_MODEL")
        or os.environ.get("CODEBUDDY_WORKER_MODEL")
        or os.environ.get("CODEBUDDY_MODEL")
    )
    cmd = _spawn_argv(
        resolved_bin,
        [
            "-y",
            "--permission-mode",
            "bypassPermissions",
        ],
    )
    valid_model = validate_model_name(worker_model)
    if valid_model:
        cmd.extend(["--model", valid_model])

    has_port_arg = any(
        arg == "--port" or arg.startswith("--port=") for arg in extra_args
    )
    if not has_port_arg:
        cmd.extend(["--port", "0"])

    cmd.extend(
        [
            "--output-format",
            "json",
            "--no-session-persistence",
            "--max-turns",
            str(max_turns),
            *extra_args,
        ]
    )

    if use_stdin:
        cmd.append("-p")
    else:
        cmd.extend(["-p", prompt])

    # issue #16: the raw worker transcript is the top post-mortem artifact
    # (lesson: run 558a138f54eb) — always persisted next to the run log.
    prompt_artifact = flow_logging.write_artifact("worker-prompt.txt", prompt)
    flow_logging.emit(
        "worker.round.start",
        model=valid_model or "(default)",
        max_turns=max_turns,
        timeout_sec=timeout_sec,
        stdin_prompt=use_stdin,
        prompt_len=len(prompt),
        prompt_artifact=prompt_artifact or None,
    )
    started = time.perf_counter()
    res = await run_subprocess_safe(
        cmd,
        cwd=worktree,
        env=env,
        timeout_sec=float(timeout_sec),
        stdin_text=prompt if use_stdin else None,
    )
    duration_ms = (time.perf_counter() - started) * 1000
    stdout_artifact = flow_logging.write_artifact("worker-stdout.json", res.stdout or "")
    stderr_artifact = flow_logging.write_artifact("worker-stderr.txt", res.stderr or "")
    if res.timed_out:
        flow_logging.emit(
            "worker.round",
            level=logging.ERROR,
            outcome="timeout",
            returncode=res.returncode,
            duration_ms=duration_ms,
            stdout_artifact=stdout_artifact or None,
            stderr_artifact=stderr_artifact or None,
            stderr_tail=res.stderr[-2000:],
        )
        raise RuntimeError(f"CodeBuddy Worker 执行超时 ({timeout_sec}s): {res.stderr}")
    if res.returncode != 0:
        flow_logging.emit(
            "worker.round",
            level=logging.ERROR,
            outcome="nonzero_exit",
            returncode=res.returncode,
            duration_ms=duration_ms,
            stdout_artifact=stdout_artifact or None,
            stderr_artifact=stderr_artifact or None,
            stderr_tail=res.stderr[-2000:],
        )
        raise RuntimeError(
            f"CodeBuddy Worker 异常退出 (exit={res.returncode}): {res.stderr[:1000]}"
        )

    text = extract_cli_text(res.stdout)
    usage = extract_cli_usage(res.stdout)
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            # issue #28: real worker receipts sometimes use `files_changed`;
            # normalize to `changed_files` so the log count and downstream
            # repair hints see the actual list (verify still audits physically).
            if "changed_files" not in parsed and isinstance(parsed.get("files_changed"), list):
                parsed["changed_files"] = parsed["files_changed"]
            if usage and "usage" not in parsed:
                parsed["usage"] = usage
            flow_logging.emit(
                "worker.round",
                outcome="ok",
                returncode=0,
                duration_ms=duration_ms,
                stdout_artifact=stdout_artifact or None,
                stderr_artifact=stderr_artifact or None,
                parsed_keys=sorted(str(key) for key in parsed)[:20],
                changed_files_count=len(parsed.get("changed_files") or []),
                summary_len=len(str(parsed.get("summary") or "")),
                **usage,
            )
            return parsed
        flow_logging.emit(
            "worker.round",
            outcome="ok_unparsed",
            returncode=0,
            duration_ms=duration_ms,
            stdout_artifact=stdout_artifact or None,
            stderr_artifact=stderr_artifact or None,
            **usage,
        )
        out_unparsed: dict[str, Any] = {"changed_files": [], "summary": str(parsed)[:500]}
        if usage:
            out_unparsed["usage"] = usage
        return out_unparsed
    except json.JSONDecodeError:
        flow_logging.emit(
            "worker.round",
            outcome="ok_text",
            returncode=0,
            duration_ms=duration_ms,
            stdout_artifact=stdout_artifact or None,
            stderr_artifact=stderr_artifact or None,
            **usage,
        )
        out_text: dict[str, Any] = {"changed_files": [], "summary": text[:500]}
        if usage:
            out_text["usage"] = usage
        return out_text
