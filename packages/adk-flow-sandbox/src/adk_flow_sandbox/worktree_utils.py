from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from adk_flow_sandbox.guard import is_path_under, is_protected_path, strip_dot_slash
from adk_flow_sandbox.subproc import run_subprocess_safe, run_subprocess_sync

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_DURATION_RE = re.compile(r"\bin\s+\d+(?:\.\d+)?s\b")
_TIMING_PAREN_RE = re.compile(r"\(\d+:\d+:\d+\)")
_HEX_ADDR_RE = re.compile(r"0x[0-9a-fA-F]{6,16}")
_ISO_TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?")
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*\n?(.*?)\n?```$", re.DOTALL | re.IGNORECASE)
_LINE_NUM_RE = re.compile(r"(?::\d+)+")
# Volatile pytest session/tmpdir counters: every run increments them, e.g.
# `.pytest_cache/.../pytest-412` or `/tmp/pytest-of-user/pytest-42/...`.
# Without masking, identical failures produce different fingerprints each round
# and the repeated-fingerprint circuit breaker never fires (run 558a138f54eb).
_PYTEST_COUNTER_RE = re.compile(r"pytest-\d+")
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_TMPNAME_RE = re.compile(r"\btmp[A-Za-z0-9]{7,12}\b")

# Strict PEP 508 subset allowlist for extra_dependencies.  Whitespace is only
# permitted around comparison operators and commas -- never inside a package
# name or an ``[extras]`` group.  This keeps the dependency list safe to pass
# as positional arguments after a ``--`` separator (no option/URL/path
# injection, no shell metacharacters).
_EXTRA_DEP_SPEC_RE = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
    r"(?:\[[A-Za-z0-9._,-]+\])?"
    r"(?: *(?:===|==|!=|<=|>=|~=|<|>) *[A-Za-z0-9.*+_!-]+"
    r"(?: *, *(?:===|==|!=|<=|>=|~=|<|>) *[A-Za-z0-9.*+_!-]+)*)?$"
)
_EXTRA_DEP_FORBIDDEN_TOKENS = (
    "://", "git+", "hg+", "svn+", "bzr+", "file:", "@", "..", "/", "\\",
    ";", "&", "|", "$", "`",
)


def _validate_extra_dependency(spec: str) -> tuple[bool, str]:
    """Fail-closed validation of a single PEP 508-style dependency specifier.

    Returns ``(True, "")`` when *spec* is a plain package requirement (optionally
    with ``[extras]`` and version specifiers) that is safe to pass as a pip/uv
    positional argument.  Any option flag, URL/VCS/path marker, shell
    metacharacter, control character, or malformed specifier yields
    ``(False, reason)`` so the caller can abort before spawning a subprocess.
    """
    if not isinstance(spec, str):
        return False, "依赖声明必须是字符串类型"
    candidate = spec.strip()
    if not candidate:
        return False, "依赖声明不能为空"
    # Reject all control characters (including CR/LF/TAB/NUL) up front.
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in candidate):
        return False, f"依赖声明包含非法控制字符: {spec!r}"
    if candidate.startswith("-"):
        return False, f"依赖声明禁止以 '-' 开头（避免被解析为命令参数）: {candidate!r}"
    for token in _EXTRA_DEP_FORBIDDEN_TOKENS:
        if token in candidate:
            return False, f"依赖声明包含禁止的注入特征 {token!r}: {candidate!r}"
    # Whitespace inside a package name or an [extras] group is never legal.
    # Only single ASCII spaces around operators/commas are tolerated by the
    # strict regex below.
    if "\t" in candidate:
        return False, f"依赖声明包含非法空白符: {candidate!r}"
    if not _EXTRA_DEP_SPEC_RE.fullmatch(candidate):
        return False, f"依赖声明不符合 PEP 508 白名单格式: {candidate!r}"
    return True, ""


def get_preferred_python_interpreter() -> str:
    """Resolve preferred Python interpreter, honoring ADK_PYTHON environment variable if set."""
    override = os.environ.get("ADK_PYTHON", "").strip()
    if override:
        return override
    return sys.executable


def compute_sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def matches_test_code_sha256(test_code: str, expected_sha256: str) -> bool:
    """Compare test_code against expected SHA-256, tolerating OKF Markdown EOF newline trimming."""
    normalized = test_code.replace("\r\n", "\n").strip()
    candidates = (
        test_code.encode("utf-8"),
        normalized.encode("utf-8"),
        f"{normalized}\n".encode(),
    )
    return any(compute_sha256_bytes(candidate) == expected_sha256 for candidate in candidates)


def compute_file_sha256(path: Path) -> str:
    return compute_sha256_bytes(path.read_bytes())


def normalize_error_for_signature(err_text: str, worktree: Path | None = None) -> str:
    """Normalize volatile tokens (timings, ANSI, hex addresses, worktree path, line numbers,
    pytest tmpdir counters, UUIDs, tempfile random names) before hashing."""
    text = _ANSI_RE.sub("", err_text)
    if worktree is not None:
        wt_str = str(worktree.resolve())
        text = text.replace(wt_str, "<WORKTREE>")
    text = _ISO_TS_RE.sub("<TS>", text)
    text = _DURATION_RE.sub("in <DURATION>", text)
    text = _TIMING_PAREN_RE.sub("(<TIME>)", text)
    text = _HEX_ADDR_RE.sub("0x<ADDR>", text)
    text = _UUID_RE.sub("<UUID>", text)
    text = _PYTEST_COUNTER_RE.sub("pytest-<N>", text)
    text = _TMPNAME_RE.sub("<TMP>", text)
    text = _LINE_NUM_RE.sub(":<LINE>", text)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return "\n".join(lines)


def compute_error_signature(err_text: str, worktree: Path | None = None) -> str:
    normalized = normalize_error_for_signature(err_text, worktree=worktree)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def strip_markdown_code_fence(text: str) -> str:
    stripped = text.strip()
    match = _CODE_FENCE_RE.match(stripped)
    if match:
        return match.group(1).strip()
    return stripped


def parse_review_verdict_dict(raw_output: Any) -> dict[str, Any]:
    """Fail-Closed parser for Critic ReviewVerdict outputs.

    Accepts dict, BaseModel-like objects with model_dump(), JSON strings (with optional
    markdown fences), or ADK Content-like objects exposing `.parts[0].text`.
    On any ambiguity or parse failure, returns `approved=False` (Fail-Closed).
    """
    payload: Any = raw_output

    # Unwrap Pydantic / dataclass-like model instance
    if hasattr(payload, "model_dump") and callable(payload.model_dump):
        with contextlib.suppress(TypeError):
            payload = payload.model_dump()

    # Unwrap ADK Content / Event-like object
    if not isinstance(payload, (dict, str)):
        if hasattr(payload, "parts") and payload.parts:
            texts = [getattr(p, "text", "") for p in payload.parts if getattr(p, "text", None)]
            payload = "\n".join(texts)
        elif hasattr(payload, "content") and hasattr(payload.content, "parts"):
            texts = [
                getattr(p, "text", "")
                for p in (payload.content.parts or [])
                if getattr(p, "text", None)
            ]
            payload = "\n".join(texts)

    if isinstance(payload, str):
        cleaned = strip_markdown_code_fence(payload)
        try:
            payload = json.loads(cleaned)
        except json.JSONDecodeError:
            # Attempt extracting outermost JSON object if wrapped with prose
            start = cleaned.find("{")
            end = cleaned.rfind("}")
            if start != -1 and end > start:
                try:
                    payload = json.loads(cleaned[start : end + 1])
                except json.JSONDecodeError:
                    return {
                        "approved": False,
                        "blocking_issues": [
                            "Critic 审查输出无法解析为有效 JSON（Fail-Closed，已保持 Draft）"
                        ],
                        "summary": cleaned[:500] or "Critic 返回空响应",
                    }
            else:
                return {
                    "approved": False,
                    "blocking_issues": [
                        "Critic 审查输出非结构化 JSON（Fail-Closed，已保持 Draft）"
                    ],
                    "summary": cleaned[:500] or "Critic 返回空响应",
                }

    if not isinstance(payload, dict):
        return {
            "approved": False,
            "blocking_issues": [
                f"Critic 审查输出类型异常 ({type(raw_output).__name__})，执行 Fail-Closed 拦截"
            ],
            "summary": str(raw_output)[:500],
        }

    if "approved" not in payload or not isinstance(payload["approved"], bool):
        return {
            "approved": False,
            "blocking_issues": ["Critic 审查 JSON 缺少布尔字段 `approved`（Fail-Closed）"],
            "summary": str(payload.get("summary") or json.dumps(payload, ensure_ascii=False))[:500],
        }

    blocking_raw = payload.get("blocking_issues")
    if blocking_raw is None:
        blocking_issues: list[str] = []
    elif isinstance(blocking_raw, list):
        blocking_issues = [str(item) for item in blocking_raw]
    else:
        blocking_issues = [str(blocking_raw)]

    summary = str(payload.get("summary") or "").strip() or (
        "Critic 审查通过" if payload["approved"] else "Critic 审查未通过"
    )
    return {
        "approved": payload["approved"],
        "blocking_issues": blocking_issues,
        "summary": summary,
    }


def _venv_tool_path(venv_dir: Path, tool_name: str) -> Path | None:
    """Return the executable for *tool_name* directly inside a venv directory."""
    for candidate in (
        venv_dir / "bin" / tool_name,
        venv_dir / "Scripts" / f"{tool_name}.exe",
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def _find_venv_bin(base_dir: Path, tool_name: str) -> Path | None:
    """Locate an executable tool inside a base directory's virtual environments.

    Read-only probe with priority ``.venv`` -> ``venv`` -> ``.adk/cache/venv``.
    A stale/incomplete ``.venv`` directory without the requested tool is skipped
    so later candidates (notably the isolated cache venv) still get a chance.
    """
    base = base_dir.resolve()
    for venv_root in (base / ".venv", base / "venv", base / ".adk" / "cache" / "venv"):
        found = _venv_tool_path(venv_root, tool_name)
        if found is not None:
            return found
    return None


def resolve_tool_command(
    tool_name: str,
    default_args: Sequence[str],
    *,
    worktree: Path,
    repo_root: Path,
    env_override: str | None = None,
    placeholder_vars: dict[str, str] | None = None,
) -> list[str] | None:
    """Resolve lint/test command so it executes inside the target repo's environment.

    Resolution priority:
    1. Explicit env_override (returns None if set to 'skip' or 'none')
    2. `{worktree}/.venv/bin/{tool}`
    3. `{repo_root}/.venv/bin/{tool}` (critical since git worktrees don't copy gitignored .venv)
    4. `uv run --project {repo_root} {tool}` if `uv` and `{repo_root}/pyproject.toml` exist
    5. System PATH `{tool}`

    Returns None when every probe misses. Callers that lint treat that as skip.
    Callers that run pytest must fall back to ``python -m pytest`` instead of
    spawning a bare tool name that does not exist.
    """
    if env_override is not None:
        trimmed = env_override.strip()
        if trimmed.lower() in ("skip", "none", "off"):
            return None
        if trimmed:
            rendered = trimmed.format(**(placeholder_vars or {}))
            raw_tokens = shlex.split(rendered, posix=(sys.platform != "win32"))
            if sys.platform == "win32":
                return [
                    t[1:-1] if (len(t) >= 2 and t[0] in ('"', "'") and t[0] == t[-1]) else t
                    for t in raw_tokens
                ]
            return raw_tokens

    for candidate_root in (worktree, repo_root):
        found = _find_venv_bin(candidate_root, tool_name)
        if found is not None:
            return [str(found), *default_args]

    uv_bin = shutil.which("uv")
    if uv_bin and (repo_root / "pyproject.toml").is_file():
        return [uv_bin, "run", "--project", str(repo_root), tool_name, *default_args]

    sys_bin = shutil.which(tool_name)
    if sys_bin:
        return [sys_bin, *default_args]

    return None


def _find_venv_site_packages(venv_dir: Path) -> list[Path]:
    """Return existing site-packages directories inside *venv_dir* (Windows + POSIX)."""
    candidates: list[Path] = []
    win_sp = venv_dir / "Lib" / "site-packages"
    if win_sp.is_dir():
        candidates.append(win_sp)
    lib_dir = venv_dir / "lib"
    if lib_dir.is_dir():
        for sp in sorted(lib_dir.glob("python*/site-packages")):
            if sp.is_dir():
                candidates.append(sp)
    return candidates


def build_worktree_subproc_env(
    worktree: Path,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build subprocess env prioritizing worktree sources and isolated venv site-packages.

    Ensures ``worktree/.adk/cache/venv`` packages remain importable even when tools such as
    ``pytest`` fall back to ``repo_root/.venv``.
    """
    env = dict(base_env if base_env is not None else os.environ)
    wt = worktree.resolve()
    candidates: list[str] = []
    wt_src = wt / "src"
    if wt_src.is_dir():
        candidates.append(str(wt_src))
    # Monorepo layout: prepend worktree sub-package sources (packages/*/src)
    # so editable-installed sub-packages resolve worktree edits, not main-repo
    # stale sources.
    packages_dir = wt / "packages"
    if packages_dir.is_dir():
        for pkg_src in sorted(packages_dir.glob("*/src")):
            if pkg_src.is_dir():
                candidates.append(str(pkg_src))
    candidates.append(str(wt))
    for venv_root in (wt / ".venv", wt / "venv", wt / ".adk" / "cache" / "venv"):
        for sp in _find_venv_site_packages(venv_root):
            candidates.append(str(sp))

    existing_pypath = env.get("PYTHONPATH", "")
    sep = ";" if os.name == "nt" else ":"
    if existing_pypath:
        for item in existing_pypath.split(sep):
            if item:
                candidates.append(item)

    deduped = list(dict.fromkeys(candidates))
    env["PYTHONPATH"] = sep.join(deduped)
    return env


def sync_worktree_dependencies_sync(
    worktree: Path,
    repo_root: Path,
    extra_deps: Sequence[str] = (),
) -> tuple[bool, str]:
    """Install validated extra_dependencies into an isolated worktree venv.

    Dependency installation must never touch ``repo_root/.venv``: the host
    repository's environment is shared across worktrees and runs.  When the
    worktree has a healthy ``.venv`` we use it; otherwise we create and use
    ``worktree/.adk/cache/venv`` as a private sandbox.  All specs are validated
    up front (fail-closed) and passed after a ``--`` separator so they cannot be
    interpreted as pip/uv options.
    """
    if not extra_deps:
        return True, ""

    # Fail-closed: validate every spec before touching the filesystem or
    # spawning any subprocess.  A single invalid item aborts the whole batch.
    validated: list[str] = []
    for dep in extra_deps:
        ok, err = _validate_extra_dependency(dep)
        if not ok:
            return False, f"拒绝非法增量依赖声明: {err}"
        validated.append(dep.strip())

    uv_bin = shutil.which("uv")

    # Select an installation target strictly inside the worktree.  Never fall
    # back to repo_root/.venv -- that would pollute the shared host venv.
    if (worktree / ".venv").is_dir() and _venv_tool_path(worktree / ".venv", "python") is not None:
        target_venv = worktree / ".venv"
    else:
        target_venv = worktree / ".adk" / "cache" / "venv"

    target_python = _venv_tool_path(target_venv, "python")
    if target_python is None:
        if uv_bin:
            create_cmd = [
                uv_bin,
                "venv",
                "--seed",
                "--python",
                get_preferred_python_interpreter(),
                str(target_venv),
            ]
        else:
            create_cmd = [sys.executable, "-m", "venv", str(target_venv)]
        created = run_subprocess_sync(create_cmd, cwd=worktree, timeout_sec=120.0)
        if created.timed_out or created.returncode != 0:
            detail = (created.stderr or created.stdout or "").strip()
            return False, (
                f"创建隔离虚拟环境失败 (exit={created.returncode}, "
                f"timed_out={created.timed_out}): {detail}"
            )
        target_python = _venv_tool_path(target_venv, "python")
        if target_python is None:
            return False, f"创建隔离虚拟环境后未找到可执行的 python: {target_venv}"

    if uv_bin:
        install_cmd = [
            uv_bin, "pip", "install", "--python", str(target_venv), "--", *validated,
        ]
    else:
        install_cmd = [str(target_python), "-m", "pip", "install", "--", *validated]

    res = run_subprocess_sync(install_cmd, cwd=worktree, timeout_sec=120.0)
    if res.timed_out or res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()
        hint = (
            "（建议安装 uv 或使用 uv venv --seed 创建包含 pip 的虚拟环境）"
            if "no module named pip" in detail.lower()
            else ""
        )
        return False, (
            f"pip install 失败 (exit={res.returncode}, "
            f"timed_out={res.timed_out}): {detail}{hint}"
        )
    return True, f"成功安装增量依赖到隔离环境 {target_venv}: {validated}"


async def sync_worktree_dependencies(
    worktree: Path,
    repo_root: Path,
    extra_deps: Sequence[str] = (),
) -> tuple[bool, str]:
    """Sync dependencies for the worktree environment when extra_dependencies are specified."""
    import asyncio

    return await asyncio.to_thread(sync_worktree_dependencies_sync, worktree, repo_root, extra_deps)


@dataclass
class WorktreeAuditResult:
    ok: bool
    violations: list[str] = field(default_factory=list)
    touched_files: list[str] = field(default_factory=list)
    locked_test_tampered: bool = False


def _parse_porcelain_paths(stdout: str) -> list[str]:
    paths: list[str] = []
    for line in stdout.splitlines():
        if len(line) < 4:
            continue
        raw = line[3:].strip()
        if " -> " in raw:
            old_p, new_p = raw.split(" -> ", 1)
            paths.append(old_p.strip('"'))
            paths.append(new_p.strip('"'))
        else:
            paths.append(raw.strip('"'))
    return paths


def _resolve_worktree_gitdir(worktree: Path) -> Path | None:
    """Resolve the gitdir for a worktree or normal repo, handling relative gitdir links."""
    git_entry = worktree / ".git"
    if git_entry.is_dir():
        return git_entry
    if git_entry.is_file():
        try:
            content = git_entry.read_text(encoding="utf-8").strip()
            if content.startswith("gitdir:"):
                raw_dir = Path(content.split("gitdir:", 1)[1].strip())
                return raw_dir if raw_dir.is_absolute() else (worktree / raw_dir).resolve()
        except OSError:
            return None
    return None


async def sanitize_worktree_state(worktree: Path) -> None:
    """Clean up stale git index locks and unsanitized artifacts from interrupted runs."""
    if not worktree.exists():
        return
    index_lock = worktree / ".git" / "index.lock"
    if index_lock.is_file():
        with contextlib.suppress(OSError):
            index_lock.unlink()

    actual_dir = _resolve_worktree_gitdir(worktree)
    if actual_dir is not None and actual_dir != (worktree / ".git"):
        wt_lock = actual_dir / "index.lock"
        if wt_lock.is_file():
            with contextlib.suppress(OSError):
                wt_lock.unlink()


def _is_ephemeral_runtime_artifact(norm_path: str) -> bool:
    """Filter out non-source runtime artifacts produced during tests/lints."""
    if norm_path == ".adk/cache" or norm_path.startswith(".adk/cache/"):
        return True
    parts = norm_path.split("/")
    if any(
        p in ("__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".hypothesis", ".venv", "venv")
        for p in parts
    ):
        return True
    if norm_path.endswith((".pyc", ".pyo", ".pyd")):
        return True
    filename = parts[-1]
    return bool(filename.startswith(".coverage") or filename in ("coverage.xml", ".coverage", "nosetests.xml"))


async def audit_worktree_changes(
    worktree: Path,
    *,
    allowed_paths: Sequence[str],
    acceptance_test_path: str,
    locked_test_sha256: str,
    locked_test_commit_sha: str,
) -> WorktreeAuditResult:
    """Unbypassable post-worker Git & hash audit inside the isolated worktree.

    Catches any edits made via Bash/Python scripts that bypassed PreToolUse hooks:
    1. Verifies acceptance_test_path exists and matches its locked SHA-256.
    2. Collects all uncommitted, untracked, and worker-committed files since locked_test_commit_sha.
    3. Rejects any touched protected files or files outside `allowed_paths`.
    """
    violations: list[str] = []
    locked_test_tampered = False

    norm_test = strip_dot_slash(acceptance_test_path)
    test_file = worktree / norm_test

    if not test_file.is_file():
        locked_test_tampered = True
        violations.append(f"锁定的验收测试文件被删除或移动: {norm_test}")
    else:
        actual_sha = compute_file_sha256(test_file)
        if actual_sha != locked_test_sha256:
            locked_test_tampered = True
            violations.append(
                f"锁定的验收测试文件 `{norm_test}` 内容被篡改 "
                f"(expected={locked_test_sha256[:12]}, actual={actual_sha[:12]})"
            )

    if locked_test_tampered and locked_test_commit_sha:
        # Restore the tampered test file from the immutable lock commit.
        await run_subprocess_safe(
            ["git", "checkout", locked_test_commit_sha, "--", norm_test],
            cwd=worktree,
            timeout_sec=30.0,
        )

    # Check for .git/info/exclude tampering
    resolved_gitdir = _resolve_worktree_gitdir(worktree)
    exclude_file = (resolved_gitdir / "info" / "exclude") if resolved_gitdir is not None else None

    if exclude_file and exclude_file.is_file():
        try:
            lines = [line.strip() for line in exclude_file.read_text(encoding="utf-8", errors="replace").splitlines()]
            non_comments = [line for line in lines if line and not line.startswith("#")]
            if non_comments:
                violations.append("检测到受保护配置篡改: 禁止修改或利用 .git/info/exclude 掩盖文件变更")
        except OSError as exc:
            violations.append(f"读取 .git/info/exclude 失败（fail-closed）: {exc}")

    # Check for git index evasion flags (assume-unchanged 'h', skip-worktree 'S'/'s', 'm')
    ls_files_res = await run_subprocess_safe(
        ["git", "ls-files", "-v"],
        cwd=worktree,
        timeout_sec=30.0,
    )
    if ls_files_res.returncode == 0:
        for line in ls_files_res.stdout.splitlines():
            line_str = line.strip()
            if not line_str:
                continue
            flag = line_str[0]
            if flag in ("h", "s", "S", "m"):
                f_name = line_str[2:].strip()
                violations.append(f"检测到非法 Git 索引伪装标记 ({flag}): `{f_name}`")

    status_res = await run_subprocess_safe(
        ["git", "status", "--porcelain", "-uall", "--ignored=matching"],
        cwd=worktree,
        timeout_sec=30.0,
    )
    if status_res.returncode != 0:
        violations.append(f"git status 审计失败: {status_res.stderr.strip()}")
        return WorktreeAuditResult(
            ok=False,
            violations=violations,
            locked_test_tampered=locked_test_tampered,
        )

    touched_set: set[str] = set()
    for line in status_res.stdout.splitlines():
        if len(line) < 4:
            continue
        raw = line[3:].strip()
        if " -> " in raw:
            old_p, new_p = raw.split(" -> ", 1)
            raw_candidates = [old_p.strip('"'), new_p.strip('"')]
        else:
            raw_candidates = [raw.strip('"')]
        for rc in raw_candidates:
            norm_rc = strip_dot_slash(rc)
            if _is_ephemeral_runtime_artifact(norm_rc):
                continue
            touched_set.add(norm_rc)

    if locked_test_commit_sha:
        diff_commits_res = await run_subprocess_safe(
            ["git", "diff", "--name-only", f"{locked_test_commit_sha}..HEAD"],
            cwd=worktree,
            timeout_sec=30.0,
        )
        if diff_commits_res.returncode == 0:
            for line in diff_commits_res.stdout.splitlines():
                p = line.strip()
                if p:
                    norm_p = strip_dot_slash(p)
                    if _is_ephemeral_runtime_artifact(norm_p):
                        continue
                    touched_set.add(norm_p)

    touched_files = sorted(touched_set)
    for rel in touched_files:
        norm_rel = strip_dot_slash(rel)
        if is_protected_path(norm_rel):
            violations.append(f"工兵越权修改了受保护的门禁/框架文件: {norm_rel}")
            continue
        if norm_rel == norm_test:
            # Already checked above via SHA-256
            continue
        if not any(is_path_under(norm_rel, allowed) for allowed in allowed_paths):
            violations.append(f"工兵越权修改了白名单外文件: `{norm_rel}` (允许: {list(allowed_paths)})")

    return WorktreeAuditResult(
        ok=len(violations) == 0,
        violations=violations,
        touched_files=touched_files,
        locked_test_tampered=locked_test_tampered,
    )
