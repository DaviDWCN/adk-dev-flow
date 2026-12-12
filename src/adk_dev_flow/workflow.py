"""Application facade for the ``adk-flow-workflow`` package.

The Google ADK graph lives in ``adk_flow_workflow``. This module binds the
services this application owns (logging, the worker, subprocess helpers) and
re-exports the workflow API so existing imports and test patches keep working.
"""

from __future__ import annotations

import sys

from adk_dev_flow import flow_logging
from adk_dev_flow.ast_graph import SymbolVisitor, audit_ast_diff
from adk_dev_flow.codebuddy_bridge import CodeBuddyLlm, run_codebuddy_worker
from adk_dev_flow.flow_log_adapters import make_adk_runner
from adk_dev_flow.providers import get_worker_provider
from adk_dev_flow.subproc import no_window_kwargs, run_subprocess_safe, run_subprocess_sync
from adk_dev_flow.worktree_utils import (
    resolve_tool_command,
    sync_worktree_dependencies,
    sync_worktree_dependencies_sync,
)
from adk_flow_orchestrator import DevPipeline
import adk_flow_workflow.host as _workflow_host
from adk_flow_workflow.engine import (
    GIT_TIMEOUT_SEC,
    MAX_DIFF_CHARS,
    MAX_REPAIR_ATTEMPTS,
    _ESCALATE_FROM,
    _FLOW_GIT_IDENTITY,
    _LOGGED_ENV_KEYS,
    _PYTEST_DETAIL_LINE_RE,
    _PYTEST_SHORT_SUMMARY_RE,
    _READONLY_TOOL_BAN_NOTICE,
    _TERMINAL_EXCEPTION_RE,
    _TRACEBACK_FILE_RE,
    _build_ast_context,
    _config_snapshot,
    _delivery_critic_enabled,
    _escalate_run,
    _find_matching_learned_rule,
    _format_critic_note,
    _format_mr_description,
    _git,
    _git_identity_resolves,
    _is_ruff_lint_target,
    _load_okf_rules,
    _match_path_pattern,
    _regression_max_files,
    _remember_without_status,
    _resolve_pytest_fallback,
    _transition_or_update,
    _validate_tdd_red_outcome,
    _verdict_from_delivery,
    assemble_diff_blocks,
    audit_symbol_alignment,
    build_impacted_tests_arg,
    collect_impacted_regression_tests,
    compute_spec_prelock_digest,
    distill_knowledge_from_run,
    enforce_deterministic_verdict_guard,
    extract_failure_fingerprint,
    extract_traceback_code_slices,
    flush_forge_outbox,
    get_git_timeout_sec,
    get_max_diff_chars,
    get_max_repair_attempts,
    get_verify_timeout_sec,
    parse_pre_critic_report_dict,
    retry_forge_delivery,
    run_isolated_tdd_red_preflight,
    run_pre_critic_review,
    run_readonly_critic_review,
    run_tdd_red_preflight,
    save_and_commit_spec_in_worktree,
    save_distilled_knowledge,
    uuid_suffix,
)
from adk_flow_workflow.builders import (
    build_dev_workflow as _build_dev_workflow,
    build_prelock_workflow as _build_prelock_workflow,
    execute_prelock_workflow,
    execute_workflow_run,
)


def build_dev_workflow(repo_root, store, gl, run_id, human_hint=None):
    """Build the dev workflow. The graph itself lives in ``adk_flow_workflow.builders``."""
    return _build_dev_workflow(repo_root, store, gl, run_id, human_hint=human_hint)


def build_prelock_workflow(repo_root, store, run_id):
    """Build the pre-lock workflow. The graph itself lives in ``adk_flow_workflow.builders``."""
    return _build_prelock_workflow(repo_root, store, run_id)

# Class alias. Tests patch ``workflow.pipeline`` and ``workflow.pipeline.audit_worktree``.
pipeline = DevPipeline

_workflow_host.bind(sys.modules[__name__])
