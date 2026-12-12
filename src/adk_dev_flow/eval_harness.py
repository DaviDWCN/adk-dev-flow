"""Repository-level replay evaluation harness for adk-dev-flow."""

from __future__ import annotations

import shutil
import time
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from adk_dev_flow import flow_logging
from adk_dev_flow.ast_graph import CodeGraph
from adk_dev_flow.forge_client import NullGitForge
from adk_dev_flow.models import AtomicTask, SpecContract
from adk_dev_flow.state_store import StateStore
from adk_dev_flow.subproc import run_subprocess_safe, run_subprocess_sync
from adk_dev_flow.workflow import execute_workflow_run


class ReplayTask(BaseModel):
    """Single historical or synthetic repository-level evaluation task."""

    task_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    allowed_paths: list[str] = Field(min_length=1)
    acceptance_test_path: str = Field(min_length=1)
    acceptance_test_code: str = Field(min_length=1)
    tasks: list[AtomicTask] = Field(min_length=1)
    base_commit: str | None = None
    target_branch: str | None = None
    require_tdd_red: bool = True
    require_mutation_gate: bool = False
    spike: bool = False


class ReplayResult(BaseModel):
    """Outcome and telemetry for a single replayed task."""

    task_id: str
    run_id: str
    status: str
    passed: bool
    attempts: int
    duration_ms: float
    escalation_reason: str = ""
    usage_summary: dict[str, Any] = Field(default_factory=dict)


class ReplaySummary(BaseModel):
    """Aggregated Pass@1, repair, cost, and latency metrics across replay tasks."""

    total: int
    passed: int
    pass_rate: float
    avg_attempts: float
    avg_duration_ms: float
    total_tokens: int
    total_cost_usd: float
    escalation_breakdown: dict[str, int] = Field(default_factory=dict)
    results: list[ReplayResult] = Field(default_factory=list)


def _detect_default_ref(repo_root: Path) -> str:
    res = run_subprocess_sync(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_root)
    branch = (res.stdout or "").strip() if res.returncode == 0 else ""
    if branch and branch != "HEAD":
        return branch
    return "HEAD"


def extract_replay_tasks_from_git(
    repo_root: Path,
    *,
    limit: int = 5,
    max_commits_scan: int = 40,
) -> list[ReplayTask]:
    """Synthesize replay evaluation tasks from recent commits touching code + tests."""
    root = Path(repo_root).resolve()
    log_res = run_subprocess_sync(
        ["git", "log", "-n", str(max(1, max_commits_scan)), "--format=%H%x09%s"],
        cwd=root,
    )
    if log_res.returncode != 0:
        return []

    tasks: list[ReplayTask] = []
    for line in (log_res.stdout or "").splitlines():
        if len(tasks) >= limit:
            break
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        sha, subject = parts[0].strip(), parts[1].strip()
        if not sha:
            continue

        parent_res = run_subprocess_sync(["git", "rev-parse", "--verify", f"{sha}^"], cwd=root)
        if parent_res.returncode != 0:
            continue
        parent_sha = parent_res.stdout.strip()

        files_res = run_subprocess_sync(
            ["git", "show", "--name-only", "--pretty=format:", sha],
            cwd=root,
        )
        if files_res.returncode != 0:
            continue
        changed = [f.strip().replace("\\", "/") for f in files_res.stdout.splitlines() if f.strip()]
        prod_py = [
            f
            for f in changed
            if f.endswith(".py") and not f.startswith("tests/") and "/tests/" not in f
        ]
        test_py = [
            f
            for f in changed
            if f.endswith(".py") and (f.startswith("tests/") or "/tests/" in f) and Path(f).name.startswith("test_")
        ]
        if not prod_py or not test_py:
            continue

        chosen_test = test_py[0]
        test_src_res = run_subprocess_sync(["git", "show", f"{sha}:{chosen_test}"], cwd=root)
        if test_src_res.returncode != 0 or not test_src_res.stdout.strip():
            continue

        tasks.append(
            ReplayTask(
                task_id=sha[:10],
                title=subject or f"Replay {sha[:8]}",
                summary=f"Replay commit {sha[:10]}: {subject}",
                base_commit=parent_sha,
                allowed_paths=prod_py,
                acceptance_test_path=chosen_test,
                acceptance_test_code=test_src_res.stdout,
                tasks=[
                    AtomicTask(
                        id="T1",
                        title=subject[:80] or "Implement change",
                        description=f"Satisfy acceptance test {chosen_test}",
                        target_files=prod_py,
                    )
                ],
                require_tdd_red=True,
            )
        )
    return tasks


async def _cleanup_eval_artifacts(repo_root: Path, worktree_path: str | None, branch: str | None) -> None:
    if worktree_path:
        wt = Path(worktree_path)
        if wt.exists():
            await run_subprocess_safe(["git", "worktree", "remove", "--force", str(wt)], cwd=repo_root)
            shutil.rmtree(wt, ignore_errors=True)
        await run_subprocess_safe(["git", "worktree", "prune"], cwd=repo_root)
    if branch and branch.startswith("adk/"):
        await run_subprocess_safe(["git", "branch", "-D", branch], cwd=repo_root)


async def evaluate_replay_tasks(
    repo_root: Path,
    tasks: Sequence[ReplayTask],
    *,
    cleanup_worktrees: bool = True,
    analyze_impact: bool = True,
) -> ReplaySummary:
    """Execute *tasks* end-to-end against isolated worktrees and summarize pipeline metrics."""
    root = Path(repo_root).resolve()
    store = StateStore(root)
    forge = NullGitForge()
    default_ref = _detect_default_ref(root)

    results: list[ReplayResult] = []
    escalation_breakdown: dict[str, int] = {}

    for task in tasks:
        run_id = f"eval-{task.task_id[:10]}-{uuid.uuid4().hex[:6]}"
        store.create_run(run_id)
        base_ref = (task.base_commit or "").strip() or default_ref
        target_branch = (task.target_branch or "").strip() or default_ref

        impact_dict: dict[str, Any] | None = None
        if analyze_impact:
            try:
                with CodeGraph(root) as cg:
                    cg.sync_working_tree()
                    impact_dict = cg.analyze_impact(task.allowed_paths).to_dict()
            except Exception:
                impact_dict = None

        spec = SpecContract(
            title=task.title,
            summary=task.summary,
            target_branch=target_branch,
            base_branch=base_ref,
            allowed_paths=task.allowed_paths,
            acceptance_test_path=task.acceptance_test_path,
            acceptance_test_code=task.acceptance_test_code,
            tasks=task.tasks,
            require_tdd_red=task.require_tdd_red,
            require_mutation_gate=task.require_mutation_gate,
            spike=task.spike,
            impact_analysis=impact_dict,
        )
        store.transition_run(
            run_id,
            expected_statuses=("SPEC_DRAFTING",),
            new_status="SPEC_LOCKED",
            spec_json=spec.model_dump_json(),
        )

        started = time.perf_counter()
        outcome: dict[str, Any] = {}
        try:
            outcome = await execute_workflow_run(root, store, forge, run_id)
            if not isinstance(outcome, dict):
                outcome = {}
        except Exception as exc:
            outcome = {"status": "ESCALATED", "error": repr(exc)}
        duration_ms = round((time.perf_counter() - started) * 1000, 2)

        run_row = store.get_run(run_id) or {}
        final_status = str(run_row.get("status") or outcome.get("status") or "ESCALATED")
        passed = final_status == "MR_READY"
        attempts = int(run_row.get("attempt") or 0)
        usage = flow_logging.summarize_run_usage(root, run_id)
        esc_reason = ""
        if not passed:
            esc_reason = str(outcome.get("reason") or outcome.get("error") or run_row.get("last_error_log") or "escalated")[:200]
            bucket = esc_reason.splitlines()[0][:60] if esc_reason else "unknown"
            escalation_breakdown[bucket] = escalation_breakdown.get(bucket, 0) + 1

        results.append(
            ReplayResult(
                task_id=task.task_id,
                run_id=run_id,
                status=final_status,
                passed=passed,
                attempts=attempts,
                duration_ms=duration_ms,
                escalation_reason=esc_reason,
                usage_summary=usage,
            )
        )

        if cleanup_worktrees:
            await _cleanup_eval_artifacts(
                root,
                run_row.get("worktree_path"),
                run_row.get("branch"),
            )

    total = len(results)
    passed_count = sum(1 for r in results if r.passed)
    avg_attempts = round(sum(r.attempts for r in results) / total, 3) if total else 0.0
    avg_duration = round(sum(r.duration_ms for r in results) / total, 2) if total else 0.0
    total_tokens = sum(int(r.usage_summary.get("total_tokens") or 0) for r in results)
    total_cost = round(sum(float(r.usage_summary.get("cost_usd") or 0.0) for r in results), 6)

    return ReplaySummary(
        total=total,
        passed=passed_count,
        pass_rate=round(passed_count / total, 4) if total else 0.0,
        avg_attempts=avg_attempts,
        avg_duration_ms=avg_duration,
        total_tokens=total_tokens,
        total_cost_usd=total_cost,
        escalation_breakdown=escalation_breakdown,
        results=results,
    )
