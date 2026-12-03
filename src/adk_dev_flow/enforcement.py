"""Commit-gate enforcement: issue branches must have a registered run.

Shared core for both chokepoints:
- L1' PreToolUse hook (session-level teaching moment) — ships as a
  standalone script in the plugin (no package import, plugin cache must be
  portable), see plugin/adk-dev-flow/hooks/enforce_flow.py
- L2 pre-commit hook (git-side backstop) — calls into this module via
  ``python -m adk_dev_flow.enforcement``

Policy: only commits on branches that DECLARE an issue (``NNN-*`` or
``adk/issue-N-*``) are gated; the issue must have a run whose status is not
ABORTED (an aborted run does not legitimize new commits). Branches without
an issue reference are out of scope — the constraint targets issue-driven
work, and gating chores would be a smaller-scale ritual trap.
"""

from __future__ import annotations

import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from adk_dev_flow.subproc import no_window_kwargs

# Branch declares an issue: "76-sqlite-only-..." or "adk/issue-66-5ff00b"
ISSUE_BRANCH_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^(\d+)-"),
    re.compile(r"^adk/issue-(\d+)"),
)

ADVICE = (
    "便宜合规路径：调用 flow_adopt(issue_iid={issue}, branch='{branch}') 收编现有工作，"
    "或走完整 flow_init 建单。此检查只在 commit 时发生，不拦编辑与探索。"
)

# init-and-forget defense: a SPEC_DRAFTING run is a transient draft, not a
# permanent license. Older than this, it no longer legitimizes commits —
# the issue must be adopted, progressed, or re-initialized.
SPEC_DRAFTING_STALE_HOURS = 24


def _has_fresh_registration(rows: list[tuple[str, str | None]]) -> bool:
    """True when any run row counts as a live registration.

    Non-drafting states (including ADOPTED and terminal ones) always count;
    a SPEC_DRAFTING draft counts only while younger than the staleness bound.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(hours=SPEC_DRAFTING_STALE_HOURS)
    for status, updated_at in rows:
        if status != "SPEC_DRAFTING":
            return True
        try:
            ts = datetime.fromisoformat(str(updated_at))
        except (TypeError, ValueError):
            return True  # unparseable timestamp: treat conservatively as registered
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        if ts >= cutoff:
            return True
    return False


def extract_issue(branch: str) -> int | None:
    """Return the issue number a branch declares, or None when it declares none."""
    branch = (branch or "").strip()
    for pattern in ISSUE_BRANCH_PATTERNS:
        match = pattern.match(branch)
        if match:
            try:
                return int(match.group(1))
            except (IndexError, ValueError):
                return None
    return None


def find_flow_root(start: Path) -> Path | None:
    """Walk up from start to the nearest directory holding .adk/workflow.db."""
    start = Path(start).resolve()
    for candidate in (start, *start.parents):
        if (candidate / ".adk" / "workflow.db").exists():
            return candidate
    return None


def check_branch_binding(flow_root: Path, branch: str) -> tuple[bool, str]:
    """Check a branch's declared issue has a registered, non-aborted run.

    Returns (allowed, reason). reason is empty when allowed.
    """
    issue = extract_issue(branch)
    if issue is None:
        return True, ""  # non-issue branch: out of scope
    db_path = Path(flow_root) / ".adk" / "workflow.db"
    if not db_path.exists():
        return True, ""  # project not enrolled in the flow
    try:
        conn = sqlite3.connect(str(db_path), timeout=5)
        try:
            rows = conn.execute(
                "SELECT status, updated_at FROM runs WHERE issue_iid = ? AND status != 'ABORTED'",
                (issue,),
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return True, ""  # transient DB failure: fail-open, L3 keeps bypass visible
    if _has_fresh_registration(rows):
        return True, ""
    reason = (
        f"确定性研发约束：分支 `{branch}` 宣告了 issue #{issue}，"
        f"但流程库中该 issue 没有有效 run（ABORTED 不计；SPEC_DRAFTING 超过 "
        f"{SPEC_DRAFTING_STALE_HOURS} 小时视同失效，init-and-forget 不构成豁免）。"
        + ADVICE.format(issue=issue, branch=branch)
    )
    return False, reason


PRE_COMMIT_TEMPLATE = """#!/bin/sh
# ADK deterministic dev flow — L2 registration gate (installed by flow_init/flow_adopt).
# Enforces branch<->run registration/traceability ONLY; pipeline verification
# (allowed_paths audit, test locks) lives inside flow worktrees and is NOT
# duplicated here.
# Exit 17 = deny (issue branch without a registered run — the deny reason is
# the hook's stderr and must reach the committer); anything else (including
# package-not-importable) = fail-open.
# {python} is the interpreter that installed the hook, so the gate still runs
# when `python` is not on PATH.
err=$({python} -c "import sys; import adk_dev_flow.enforcement as e; sys.exit(e.main())" 2>&1 >/dev/null)
rc=$?
if [ "$rc" -eq 17 ]; then
    [ -n "$err" ] && printf '%s\\n' "$err" >&2
    exit 1
fi
exit 0
"""


def install_pre_commit_hook(repo_root: Path) -> dict[str, Any]:
    """Install the L2 pre-commit gate into the repo's git hooks dir.

    Never clobbers an existing hook; idempotent. Best-effort: callers must
    treat failures as non-fatal (the main flow operation proceeds).
    """
    import subprocess

    repo_root = Path(repo_root)
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--git-path", "hooks"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=10,
            **no_window_kwargs(),
        )
    except Exception as exc:
        return {"installed": False, "reason": f"git rev-parse failed: {exc}"}
    if res.returncode != 0:
        return {"installed": False, "reason": "not a git repository"}
    hooks_dir = Path(res.stdout.strip())
    if not hooks_dir.is_absolute():
        hooks_dir = repo_root / hooks_dir
    hooks_dir.mkdir(parents=True, exist_ok=True)
    target = hooks_dir / "pre-commit"
    if target.exists():
        try:
            content = target.read_text(encoding="utf-8", errors="replace")
        except Exception:
            content = ""
        if "adk_dev_flow.enforcement" in content:
            return {"installed": False, "reason": "already installed", "path": str(target)}
        return {"installed": False, "reason": "existing pre-commit hook preserved", "path": str(target)}
    import shlex

    python = shlex.quote(sys.executable)
    target.write_text(PRE_COMMIT_TEMPLATE.format(python=python), encoding="utf-8")
    try:
        target.chmod(0o755)
    except Exception:
        pass
    return {"installed": True, "path": str(target)}


DENY_EXIT_CODE = 17  # distinct from generic failures so the L2 hook can tell deny apart from infra errors


def _read_check_code_flag(flow_root: Path) -> bool:
    import json
    import os

    raw = os.environ.get("ADK_CHECK_CODE_ON_COMMIT")
    if raw is None:
        for cfg_name in ("config.local.json", "config.json"):
            cfg_path = flow_root / ".adk" / cfg_name
            if cfg_path.is_file():
                try:
                    data = json.loads(cfg_path.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and "ADK_CHECK_CODE_ON_COMMIT" in data:
                        raw = str(data["ADK_CHECK_CODE_ON_COMMIT"])
                        break
                except Exception:
                    pass
    return str(raw or "0").strip().lower() in ("1", "true", "yes")


def check_code_doc_gate(flow_root: Path) -> tuple[bool, str]:
    """Validate staged/working-tree CodeGraph <-> OKF doc consistency during pre-commit."""
    import subprocess

    try:
        staged_res = subprocess.run(
            ["git", "diff", "--cached", "--name-only"],
            cwd=str(flow_root),
            capture_output=True,
            text=True,
            timeout=10,
            **no_window_kwargs(),
        )
        staged = [ln.strip() for ln in (staged_res.stdout or "").splitlines() if ln.strip()]
    except Exception:
        return True, ""

    if not any(p.endswith((".py", ".md")) for p in staged):
        return True, ""

    from adk_dev_flow.ast_graph import CodeGraph
    from adk_dev_flow.okf import validate_repo

    with CodeGraph(flow_root) as cg:
        cg.sync_working_tree()
        report = validate_repo(flow_root, check_code=True, code_graph=cg)
    if report.get("valid", True):
        return True, ""
    msgs = [f"{e['path']}: {e['message']}" for e in report.get("errors", [])[:5]]
    return (
        False,
        "代码-图谱-文档一致性门禁拦截 (ADK_CHECK_CODE_ON_COMMIT=1):\n- "
        + "\n- ".join(msgs),
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entry for the L2 pre-commit hook: python -m adk_dev_flow.enforcement.

    Exit codes: 0 allow, DENY_EXIT_CODE (17) deny, other non-zero = caller
    should treat as unknown/fail-open.
    """
    import os
    import subprocess
    import sys

    if os.environ.get("ADK_FLOW_ENFORCE", "").strip().lower() == "off":
        return 0

    cwd = Path.cwd()
    flow_root = find_flow_root(cwd)
    if flow_root is None:
        return 0
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=10,
            **no_window_kwargs(),
        )
        branch = res.stdout.strip()
    except Exception:
        return 0
    if branch and branch != "HEAD":
        allowed, reason = check_branch_binding(flow_root, branch)
        if not allowed:
            print(reason, file=sys.stderr)
            return DENY_EXIT_CODE

    if _read_check_code_flag(flow_root):
        doc_ok, doc_reason = check_code_doc_gate(flow_root)
        if not doc_ok:
            print(doc_reason, file=sys.stderr)
            return DENY_EXIT_CODE
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
