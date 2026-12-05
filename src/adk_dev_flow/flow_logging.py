"""Structured run logging for adk-dev-flow.

纯 stdlib 模块：不 import google.adk / fastmcp，可被任何层安全引用。

设计铁律（issue #13 定稿）：
1. fail-open —— 任何日志故障不得抛入业务调用方；sink 写失败即熔断计数，不再重试。
2. stdout 零写入 —— sink 只有文件与（可选）stderr；MCP 走 stdio，stdout 是协议通道。
3. 逐条落盘 —— write+flush 每条记录，进程崩溃不丢已发生记录（对比 ADK DebugLoggingPlugin
   的 after_run 才落盘：异常与取消路径 100% 丢数据，2026-12-03 实测）。

记录格式（JSONL，单行）：
``{"v":1,"ts":…,"seq":…,"pid":…,"level":"INFO","event":"…","run_id":"…","attempt":…,
  "node":"…","phase":"…","logger":"adk_flow.…","data":{…},"exc":null}``
"""

from __future__ import annotations

import contextvars
import itertools
import json
import logging
import os
import re
import shutil
import sys
import threading
import time
import traceback
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

__all__ = [
    "bind_run",
    "current_context",
    "emit",
    "emit_for",
    "get_health",
    "get_logger",
    "read_run_log",
    "reset_logging_state",
    "setup_logging",
    "write_artifact",
]

LOG_NS = "adk_flow"
ADK_NS = "google_adk"

_DEFAULT_MAX_FIELD = 2000
_DEBUG_MAX_FIELD = 20000
_SERVER_ROTATE_BYTES = 10 * 1024 * 1024
_SERVER_KEEP = 3
_RUN_FILE_CAP_BYTES = 20 * 1024 * 1024
_ARTIFACT_CAP_BYTES = 100 * 1024 * 1024
_STDERR_MAX_FIELD = 300

_STATE_LOCK = threading.RLock()


class RunContext:
    """Per-task log context, carried by a ContextVar and merged on re-bind."""

    __slots__ = ("repo_root", "run_id", "attempt", "node", "phase")

    def __init__(
        self,
        repo_root: str | None = None,
        run_id: str | None = None,
        attempt: int | None = None,
        node: str | None = None,
        phase: str | None = None,
    ) -> None:
        self.repo_root = repo_root
        self.run_id = run_id
        self.attempt = attempt
        self.node = node
        self.phase = phase


_CTX_VAR: contextvars.ContextVar[RunContext | None] = contextvars.ContextVar(
    "adk_flow_log_ctx", default=None
)


@contextmanager
def bind_run(
    repo_root: str | Path | None = None,
    run_id: str | None = None,
    attempt: int | None = None,
    node: str | None = None,
    phase: str | None = None,
) -> Iterator[RunContext]:
    """Bind (or refine) the run context for everything emitted inside the block.

    节点层调用（如 attempt/node 覆盖）只影响当前 task 的上下文副本，退出按 token 精确还原。
    """
    cur = _CTX_VAR.get()
    merged = RunContext(
        repo_root=str(repo_root) if repo_root else (cur.repo_root if cur else None),
        run_id=run_id or (cur.run_id if cur else None),
        attempt=attempt if attempt is not None else (cur.attempt if cur else None),
        node=node or (cur.node if cur else None),
        phase=phase or (cur.phase if cur else "dev"),
    )
    token = _CTX_VAR.set(merged)
    try:
        yield merged
    finally:
        _CTX_VAR.reset(token)


def current_context() -> RunContext | None:
    return _CTX_VAR.get()


def get_logger(name: str) -> logging.Logger:
    """Logger under the ``adk_flow`` namespace (handler attached at setup time)."""
    if name.startswith(LOG_NS + ".") or name == LOG_NS:
        return logging.getLogger(name)
    return logging.getLogger(LOG_NS + "." + name)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass
class LoggingConfig:
    level: int | None  # None => OFF (logging disabled entirely)
    level_name: str
    log_dir: Path
    stderr: bool
    retention_days: int


def _load_config(repo_root: Path) -> LoggingConfig:
    raw_level = (os.environ.get("ADK_LOG_LEVEL") or "INFO").strip().upper() or "INFO"
    raw_dir = (os.environ.get("ADK_LOG_DIR") or "").strip()
    raw_stderr = (os.environ.get("ADK_LOG_STDERR") or "auto").strip().lower()
    raw_retention = (os.environ.get("ADK_LOG_RETENTION_DAYS") or "30").strip()

    log_dir = Path(raw_dir) if raw_dir else Path(repo_root) / ".adk" / "logs"
    if raw_stderr in ("1", "true", "yes", "on"):
        stderr = True
    elif raw_stderr in ("0", "false", "no", "off"):
        stderr = False
    else:  # auto: only when a real console is attached
        stderr = False if sys.stderr is None else bool(getattr(sys.stderr, "isatty", lambda: False)())
    try:
        retention_days = max(0, int(raw_retention))
    except ValueError:
        retention_days = 30

    if raw_level == "OFF":
        return LoggingConfig(None, "OFF", log_dir, stderr, retention_days)
    numeric = getattr(logging, raw_level, None)
    if not isinstance(numeric, int):
        numeric = logging.INFO
        raw_level = "INFO"
    return LoggingConfig(numeric, raw_level, log_dir, stderr, retention_days)


# ---------------------------------------------------------------------------
# Redaction (rules borrowed from ADK debug_logging_plugin, issue #13)
# ---------------------------------------------------------------------------

# google/adk/plugins/debug_logging_plugin.py:82-188 的规则按常量复制（模块私有，
# 跨版本不稳定，注释注明出处）。规则：完整集合 + 敏感子串 + *_token 后缀（camel/连字符归一）。


def _is_sensitive_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    normalized = key.strip().lower().replace("-", "_")
    for prefix in ("app:", "user:", "temp:"):
        if normalized.startswith(prefix):
            normalized = normalized[len(prefix):]
    if normalized in (
        "access_token",
        "api_key",
        "auth_code",
        "authorization",
        "client_secret",
        "code_verifier",
        "id_token",
        "password",
        "private_key",
        "private_key_id",
        "proxy_authorization",
        "refresh_token",
        "secret",
        "sig",
        "signature",
        "token",
        "x_api_key",
        "x_goog_credential",
        "x_goog_security_token",
        "x_goog_signature",
    ):
        return True
    if normalized.endswith("_token") and normalized != "adk_worker_token":
        return True
    return any(
        marker in normalized
        for marker in ("api_key", "credentials", "passwd", "password", "private_key", "secret")
    )


_SECRET_ENV_SUFFIXES = ("_TOKEN", "_SECRET", "_PASSWORD", "_API_KEY")
_SECRET_ENV_NAMES = {"GITHUB_TOKEN", "GITLAB_TOKEN"}
_SECRET_ENV_EXEMPT = {"ADK_WORKER_TOKEN"}  # 该键装的是 run_id，不是密钥

_URL_USERINFO_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/@\s:]+):([^@\s]+)@")
_BEARER_RE = re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)[A-Za-z0-9._\-]+")
_TOKEN_PREFIX_RE = re.compile(
    r"\b(?:glpat-[A-Za-z0-9_\-]{15,}"
    r"|gh[pousr]_[A-Za-z0-9]{30,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|sk-[A-Za-z0-9_\-]{20,}"
    r"|xox[baprs]-[A-Za-z0-9\-]{10,})\b"
)
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY( BLOCK)?-----"
    r".*?(-----END [A-Z0-9 ]*PRIVATE KEY( BLOCK)?-----|\Z)",
    re.DOTALL,
)


def _collect_secret_values() -> list[str]:
    values: list[str] = []
    for name, value in os.environ.items():
        if name in _SECRET_ENV_EXEMPT or not isinstance(value, str):
            continue
        upper = name.upper()
        if upper in _SECRET_ENV_NAMES or (
            upper.endswith(_SECRET_ENV_SUFFIXES) and upper not in _SECRET_ENV_EXEMPT
        ):
            if len(value) >= 8:
                values.append(value)
    values.sort(key=len, reverse=True)
    return values


def redact_text(text: str) -> str:
    """Redact known secret values and token-shaped substrings from free text."""
    if not isinstance(text, str) or not text:
        return text
    for secret in _STATE.secret_values:
        if secret and secret in text:
            text = text.replace(secret, "[REDACTED]")
    if "://" in text:
        text = _URL_USERINFO_RE.sub(r"\1\2:[REDACTED]@", text)
    if "uthorization" in text:
        text = _BEARER_RE.sub(r"\1[REDACTED]", text)
    if re.search(r"(glpat-|gh[pousr]_|github_pat_|AKIA|sk-|xox[baprs]-)", text):
        text = _TOKEN_PREFIX_RE.sub("[REDACTED]", text)
    if "PRIVATE KEY" in text:
        text = _PRIVATE_KEY_RE.sub("[REDACTED]", text)
    return text


def redact_mapping(data: dict[str, Any]) -> dict[str, Any]:
    """Drop values of sensitive-named keys from a plain dict (shallow-ish, recursive)."""
    out: dict[str, Any] = {}
    for key, value in data.items():
        if _is_sensitive_key(key):
            out[str(key)] = "[REDACTED:%s]" % key
        elif isinstance(value, dict):
            out[str(key)] = redact_mapping(value)
        else:
            out[str(key)] = value
    return out


# ---------------------------------------------------------------------------
# Bounding (field truncation with explicit markers)
# ---------------------------------------------------------------------------


def _bound_str(text: str, max_len: int) -> str | dict[str, Any]:
    if len(text) <= max_len:
        return text
    return {"_truncated": True, "_original_len": len(text), "_head": text[:max_len]}


def _bound_value(value: Any, max_len: int, depth: int = 0) -> Any:
    if value is None or isinstance(value, (int, float, bool)):
        return value
    if isinstance(value, str):
        return _bound_str(redact_text(value), max_len)
    if depth > 4:
        return _bound_str(redact_text(str(value)), max_len)
    if isinstance(value, dict):
        bounded: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= 100:
                bounded["_more_keys"] = len(value) - 100
                break
            if _is_sensitive_key(key):
                bounded[str(key)] = "[REDACTED:%s]" % key
            else:
                bounded[str(key)] = _bound_value(item, max_len, depth + 1)
        return bounded
    if isinstance(value, (list, tuple)):
        items = list(value)
        out_list = [_bound_value(item, max_len, depth + 1) for item in items[:50]]
        if len(items) > 50:
            out_list.append({"_more_items": len(items) - 50})
        return out_list
    try:
        dumped = json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        dumped = str(value)
    return _bound_str(redact_text(dumped), max_len)


# ---------------------------------------------------------------------------
# Handler and sinks
# ---------------------------------------------------------------------------


class _Target:
    """One append-mode file sink with cap handling and a permanent circuit breaker.

    每条记录打开-追加-关闭（不缓存句柄）：Windows 下不长期持锁，保留清理与
    临时目录回收不再被占用阻塞；写完即入内核页缓存，进程崩溃不丢已发生记录。
    """

    def __init__(self, path: Path, cap_bytes: int, rotate_keep: int = 0) -> None:
        self.path = path
        self.cap_bytes = cap_bytes
        self.rotate_keep = rotate_keep
        self.disabled = False
        self.writes = 0

    def _size(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    def rotate(self) -> None:
        """server.jsonl 轮转：cur -> .1（旧的 .1 直接覆盖）。"""
        for index in range(self.rotate_keep - 1, 0, -1):
            src = self.path.with_name(f"{self.path.name}.{index}")
            dst = self.path.with_name(f"{self.path.name}.{index + 1}")
            if src.exists():
                try:
                    dst.unlink(missing_ok=True)
                except OSError:
                    pass
                try:
                    src.replace(dst)
                except OSError:
                    pass
        try:
            self.path.replace(self.path.with_name(f"{self.path.name}.1"))
        except OSError:
            pass

    def write(self, line: str) -> None:
        if self.disabled:
            raise OSError("target disabled (circuit breaker open)")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(line)
        self.writes += 1

    def close(self) -> None:
        return None


class JsonlHandler(logging.Handler):
    """Core sink handler: one JSON line per record, crash-safe, fail-open."""

    def __init__(self, config: LoggingConfig) -> None:
        super().__init__(level=logging.NOTSET)
        self._adk_flow_handler = True  # marker for idempotent re-setup
        self.config = config
        self.seq = itertools.count(1)
        self.targets: dict[str, _Target] = {}
        self.dropped = 0
        self.capped_drops = 0
        self.capped_marked: set[str] = set()
        self.artifact_sizes: dict[str, int] = {}

    # -- target selection ---------------------------------------------------

    def _target_for(self, ctx: RunContext | None) -> tuple[_Target, int]:
        if ctx is not None and ctx.run_id:
            base = self._log_root(ctx)
            path = base / "runs" / ctx.run_id / "events.jsonl"
            return self._get_target(path), _RUN_FILE_CAP_BYTES
        base = self._log_root(ctx)
        return self._get_target(base / "server.jsonl"), _SERVER_ROTATE_BYTES

    def _log_root(self, ctx: RunContext | None) -> Path:
        if _STATE.config is not None:
            return _STATE.config.log_dir
        root = (ctx.repo_root if ctx else None) or _STATE.default_repo_root or Path.cwd()
        return Path(root) / ".adk" / "logs"

    def _get_target(self, path: Path) -> _Target:
        key = str(path)
        target = self.targets.get(key)
        if target is None:
            target = _Target(path, cap_bytes=0, rotate_keep=0)
            self.targets[key] = target
        return target

    # -- emit ---------------------------------------------------------------

    def emit(self, record: logging.LogRecord) -> None:  # type: ignore[override]
        try:
            self._emit(record)
        except Exception:
            self.dropped += 1
            # fail-open: swallow everything; never break the calling flow

    def _emit(self, record: logging.LogRecord) -> None:
        ctx = _CTX_VAR.get()
        data = getattr(record, "data", None)
        if not isinstance(data, dict):
            data = {"value": data} if data is not None else {}
        max_field = _DEBUG_MAX_FIELD if record.levelno <= logging.DEBUG else _DEFAULT_MAX_FIELD
        payload = {
            "v": 1,
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "seq": next(self.seq),
            "pid": os.getpid(),
            "level": record.levelname,
            "event": redact_text(record.getMessage())[:300],
            "run_id": ctx.run_id if ctx else None,
            "attempt": ctx.attempt if ctx else None,
            "node": ctx.node if ctx else None,
            "phase": ctx.phase if ctx else None,
            "logger": record.name,
            "data": _bound_value(data, max_field),
            "exc": (
                "".join(traceback.format_exception(*record.exc_info)) if record.exc_info else None
            ),
        }
        target, _cap = self._target_for(ctx)
        path_key = str(target.path)
        size = target._size()
        if target.path.name == "events.jsonl" and size >= _RUN_FILE_CAP_BYTES:
            if record.levelno < logging.WARNING:
                self.capped_drops += 1
                return
            if path_key not in self.capped_marked:
                self.capped_marked.add(path_key)
        if target.path.name == "server.jsonl" and size >= _SERVER_ROTATE_BYTES:
            target.rotate()
        line = json.dumps(payload, ensure_ascii=False, default=str) + "\n"
        try:
            target.write(line)
        except Exception:
            target.disabled = True
            target.close()
            raise  # caught by emit() -> dropped += 1

    # -- artifacts ----------------------------------------------------------

    def write_artifact(self, name: str, content: str, run_id: str, repo_root: str | Path) -> str:
        try:
            base = Path(repo_root) / ".adk" / "logs"
            run_dir = base / "runs" / run_id
            used = self.artifact_sizes.get(run_id, 0)
            encoded_len = len(content.encode("utf-8", errors="replace"))
            if used + encoded_len > _ARTIFACT_CAP_BYTES:
                self.dropped += 1
                return ""
            safe_name = re.sub(r"[^A-Za-z0-9._\-]", "_", name)[:80]
            path = run_dir / "artifacts" / ("%06d-%s" % (next(self.seq), safe_name))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(redact_text(content), encoding="utf-8", newline="")
            self.artifact_sizes[run_id] = used + encoded_len
            return str(path)
        except Exception:
            self.dropped += 1
            return ""


class _StderrHumanFormatter(logging.Formatter):
    """Compact human-readable line for tty tailing."""

    def format(self, record: logging.LogRecord) -> str:
        ctx = _CTX_VAR.get()
        data = getattr(record, "data", None)
        parts: list[str] = []
        if isinstance(data, dict):
            for key, value in list(data.items())[:8]:
                text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
                text = redact_text(str(text))
                if len(text) > _STDERR_MAX_FIELD:
                    text = text[:_STDERR_MAX_FIELD] + "…"
                parts.append(f"{key}={text}")
        suffix = (" [" + str(ctx.node) + "]") if ctx is not None and ctx.node else ""
        exc_text = ""
        if record.exc_info:
            exc_text = "\n" + "".join(traceback.format_exception(*record.exc_info)).rstrip()
        return "%s %s %s%s %s%s" % (
            datetime.now(timezone.utc).strftime("%H:%M:%S.%f")[:-3],
            record.levelname,
            record.getMessage(),
            suffix,
            " ".join(parts),
            exc_text,
        )


# ---------------------------------------------------------------------------
# Global state / setup
# ---------------------------------------------------------------------------


class _State:
    def __init__(self) -> None:
        self.configured = False
        self.config: LoggingConfig | None = None
        self.default_repo_root: str | None = None
        self.handler: JsonlHandler | None = None
        self.secret_values: list[str] = []


_STATE = _State()


def setup_logging(repo_root: str | Path) -> LoggingConfig | None:
    """Idempotent sink configuration. Safe to call from every entry point."""
    repo_root = str(Path(repo_root).resolve())
    with _STATE_LOCK:
        if _STATE.configured and _STATE.default_repo_root == repo_root:
            return _STATE.config
        config = _load_config(Path(repo_root))
        _STATE.secret_values = _collect_secret_values()
        _STATE.default_repo_root = repo_root
        _STATE.config = config

        ns_logger = logging.getLogger(LOG_NS)
        for existing in list(ns_logger.handlers):
            if getattr(existing, "_adk_flow_handler", False):
                ns_logger.removeHandler(existing)
        if config.level is None:  # OFF: fully silent, also suppress lastResort
            ns_logger.propagate = False
            ns_logger.setLevel(logging.CRITICAL + 1)
            ns_logger.addHandler(logging.NullHandler())
            _STATE.configured = True
            _STATE.handler = None
            return config

        handler = JsonlHandler(config)
        ns_logger.setLevel(config.level)
        ns_logger.propagate = False
        ns_logger.addHandler(handler)

        if config.stderr and sys.stderr is not None:
            stderr_handler = logging.StreamHandler(sys.stderr)
            stderr_handler.setFormatter(_StderrHumanFormatter())
            stderr_handler._adk_flow_handler = True  # type: ignore[attr-defined]
            ns_logger.addHandler(stderr_handler)

        # ADK internals: same file sink. Default WARNING; DEBUG config raises the
        # workflow namespace so node started/end/cancelled lines are captured too.
        adk_logger = logging.getLogger(ADK_NS)
        adk_logger.setLevel(logging.WARNING)
        if not any(getattr(h, "_adk_flow_handler", False) for h in adk_logger.handlers):
            adk_logger.addHandler(handler)
        if config.level == logging.DEBUG:
            logging.getLogger(ADK_NS + ".workflow").setLevel(logging.DEBUG)

        _STATE.handler = handler
        _STATE.configured = True
        _sweep_retention(config)
        return config


def _sweep_retention(config: LoggingConfig) -> None:
    if config.retention_days <= 0:
        return
    runs_dir = config.log_dir / "runs"
    if not runs_dir.is_dir():
        return
    cutoff = time.time() - config.retention_days * 86400
    for child in runs_dir.iterdir():
        if not child.is_dir():
            continue
        try:
            if child.stat().st_mtime >= cutoff:
                continue
            shutil.rmtree(child, ignore_errors=True)
        except OSError:
            continue  # occupied by this or another process; skip


def reset_logging_state() -> None:
    """Test helper: detach handlers, close files, clear state and secrets."""
    with _STATE_LOCK:
        for name in (LOG_NS, ADK_NS, ADK_NS + ".workflow"):
            logger_obj = logging.getLogger(name)
            for existing in list(logger_obj.handlers):
                if getattr(existing, "_adk_flow_handler", False):
                    logger_obj.removeHandler(existing)
            if name == LOG_NS:
                logger_obj.setLevel(logging.NOTSET)
                logger_obj.propagate = True
        if _STATE.handler is not None:
            for target in _STATE.handler.targets.values():
                target.close()
        _STATE.configured = False
        _STATE.config = None
        _STATE.handler = None
        _STATE.secret_values = []
        _STATE.default_repo_root = None


def get_health() -> dict[str, Any]:
    handler = _STATE.handler
    if handler is None:
        return {"configured": _STATE.configured, "level": _STATE.config.level_name if _STATE.config else None,
                "dropped": 0, "capped_drops": 0, "targets_disabled": []}
    return {
        "configured": True,
        "level": _STATE.config.level_name if _STATE.config else None,
        "dropped": handler.dropped,
        "capped_drops": handler.capped_drops,
        "targets_disabled": [t.path.name for t in handler.targets.values() if t.disabled],
    }


# ---------------------------------------------------------------------------
# Emit entry points
# ---------------------------------------------------------------------------


def emit(event: str, level: int = logging.INFO, exc_info: Any = None, **fields: Any) -> None:
    """Emit inside the current run context (unbound records go to server.jsonl)."""
    get_logger("runtime").log(level, event, extra={"data": fields}, exc_info=exc_info)


def emit_for(
    run_id: str,
    repo_root: str | Path,
    event: str,
    level: int = logging.INFO,
    exc_info: Any = None,
    attempt: int | None = None,
    node: str | None = None,
    phase: str | None = None,
    **fields: Any,
) -> None:
    """Emit with an explicit run context (e.g. from a task done-callback)."""
    token = _CTX_VAR.set(
        RunContext(repo_root=str(repo_root), run_id=run_id, attempt=attempt, node=node, phase=phase)
    )
    try:
        get_logger("runtime").log(level, event, extra={"data": fields}, exc_info=exc_info)
    finally:
        _CTX_VAR.reset(token)


def write_artifact(
    name: str,
    content: str,
    run_id: str | None = None,
    repo_root: str | Path | None = None,
) -> str:
    """Persist a large raw payload next to the run log; returns its path ("" on skip)."""
    ctx = _CTX_VAR.get()
    run_id = run_id or (ctx.run_id if ctx else None)
    repo_root = repo_root or (ctx.repo_root if ctx else None) or _STATE.default_repo_root
    if not run_id or not repo_root or _STATE.handler is None:
        return ""
    return _STATE.handler.write_artifact(name, content, run_id, repo_root)


# ---------------------------------------------------------------------------
# Read path (issue #17 flow_logs)
# ---------------------------------------------------------------------------

_TAIL_MAX_TOTAL = 16 * 1024 * 1024


def _tail_lines(path: Path, max_bytes: int) -> list[str]:
    try:
        size = path.stat().st_size
    except OSError:
        return []
    with open(path, "rb") as handle:
        handle.seek(max(0, size - max_bytes))
        blob = handle.read()
    lines = blob.splitlines()
    if size > max_bytes and lines:
        lines = lines[1:]  # first line is likely partial
    return [line.decode("utf-8", errors="replace") for line in lines if line.strip()]


def _render_timeline(record: dict[str, Any]) -> str:
    ts = str(record.get("ts") or "")
    clock = ts[11:23] if len(ts) >= 23 else ts
    node = record.get("node")
    parts = [f"{clock} {record.get('level', ''):<7} {record.get('event', '')}"]
    if node:
        parts.append("[%s]" % node)
    data = record.get("data")
    if isinstance(data, dict):
        for key, value in list(data.items())[:6]:
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
            if len(text) > 60:
                text = text[:60] + "…"
            parts.append(f"{key}={text}")
    return " ".join(parts)


def read_run_log(
    run_id: str,
    repo_root: str | Path | None = None,
    limit: int = 50,
    event: str | None = None,
    level: str | None = None,
    grep: str | None = None,
    newest_first: bool = True,
    format: str = "json",  # noqa: A002 - MCP tool surface name
) -> dict[str, Any]:
    """Tail a run's events.jsonl with optional filters; never raises."""
    try:
        repo = Path(repo_root) if repo_root else Path(_STATE.default_repo_root or Path.cwd())
        run_dir = repo / ".adk" / "logs" / "runs" / run_id
        path = run_dir / "events.jsonl"
        result: dict[str, Any] = {
            "run_id": run_id,
            "log_dir": str(run_dir) if path.exists() else None,
            "exists": path.exists(),
            "total": 0,
            "records": [],
            "health": get_health(),
        }
        if not path.exists():
            return result

        level_no = getattr(logging, (level or "").strip().upper(), None) if level else None
        # single bounded tail window: records beyond 16 MB from the end are not reachable
        lines = _tail_lines(path, _TAIL_MAX_TOTAL)
        matched: list[dict[str, Any]] = []
        for raw in reversed(lines) if newest_first else lines:
            if grep and grep not in raw:
                continue
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if event and record.get("event") != event:
                continue
            if level_no is not None and _level_number(record.get("level", "")) < level_no:
                continue
            matched.append(record)
            if len(matched) >= limit:
                break
        result["total"] = len(matched)
        if format == "timeline":
            result["timeline"] = "\n".join(_render_timeline(record) for record in matched)
        else:
            result["records"] = matched
        return result
    except Exception as exc:  # never raise into the MCP tool layer
        return {"run_id": run_id, "exists": False, "total": 0, "records": [], "error": repr(exc)}


_LEVEL_ORDER = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}


def _level_number(name: str) -> int:
    return _LEVEL_ORDER.get(str(name).strip().upper(), 0)


def summarize_run_usage(repo_root: str | Path, run_id: str) -> dict[str, Any]:
    """Aggregate LLM token & cost metrics from a run's events.jsonl (fail-open)."""
    summary: dict[str, Any] = {
        "calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cached_tokens": 0,
        "total_tokens": 0,
        "cost_usd": 0.0,
        "total_duration_ms": 0.0,
    }
    try:
        base = Path(repo_root)
        events_path = base / ".adk" / "logs" / "runs" / run_id / "events.jsonl"
        if not events_path.is_file():
            alt_path = base / "runs" / run_id / "events.jsonl"
            if alt_path.is_file():
                events_path = alt_path
            else:
                return summary
        with events_path.open("r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    rec = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if rec.get("event") not in ("worker.round", "critic.call"):
                    continue
                data = rec.get("data")
                if not isinstance(data, dict):
                    continue
                summary["calls"] += 1
                summary["input_tokens"] += int(data.get("input_tokens") or 0)
                summary["output_tokens"] += int(data.get("output_tokens") or 0)
                summary["cached_tokens"] += int(data.get("cached_tokens") or 0)
                summary["total_tokens"] += int(data.get("total_tokens") or 0)
                summary["cost_usd"] += float(data.get("cost_usd") or 0.0)
                summary["total_duration_ms"] += float(data.get("duration_ms") or 0.0)
        summary["cost_usd"] = round(summary["cost_usd"], 6)
        summary["total_duration_ms"] = round(summary["total_duration_ms"], 2)
    except Exception:
        pass
    return summary
