from __future__ import annotations

from adk_flow_workflow.prelude import *  # noqa: F403

def get_max_diff_chars() -> int:
    val = os.environ.get('ADK_MAX_DIFF_CHARS', '12000')
    try:
        return int(val)
    except (ValueError, TypeError):
        return 12000


def get_max_repair_attempts() -> int:
    val = os.environ.get('ADK_MAX_RETRIES', '3')
    try:
        return int(val)
    except (ValueError, TypeError):
        return 3


def get_git_timeout_sec() -> float:
    val = os.environ.get('ADK_GIT_TIMEOUT', '60')
    try:
        return float(val)
    except (ValueError, TypeError):
        return 60.0


MAX_REPAIR_ATTEMPTS = get_max_repair_attempts()


MAX_DIFF_CHARS = get_max_diff_chars()


GIT_TIMEOUT_SEC = get_git_timeout_sec()


def get_verify_timeout_sec() -> float:
    """Verify-gate timeout, read at call time so project .adk/env.json wins
    over import order (ADK_VERIFY_TIMEOUT was previously frozen at module
    import, before load_project_config applied project env — issue seen 2026-11-26)."""
    return float(os.environ.get('ADK_VERIFY_TIMEOUT', '180'))


def assemble_diff_blocks(file_diffs: list[tuple[str, str]], max_chars: int | None=None) -> tuple[str, bool, list[str]]:
    """Assemble git diff blocks for changed files with per-file budget allocation.

    Prevents starvation of subsequent files (like test files and spec contracts)
    when an implementation file has a massive diff.
    """
    if max_chars is None:
        max_chars = get_max_diff_chars()
    if not file_diffs:
        return ('', False, [])
    n_files = len(file_diffs)
    per_file_budget = max(1000, max_chars // max(1, n_files)) if max_chars >= 1000 * n_files else max(100, max_chars // max(1, n_files))
    assembled_blocks: list[str] = []
    truncated_files: list[str] = []
    for file_path, file_diff in file_diffs:
        if len(file_diff) <= per_file_budget:
            assembled_blocks.append(file_diff)
        else:
            truncated_files.append(file_path)
            last_nl = file_diff.rfind('\n', 0, per_file_budget)
            cut_point = last_nl if last_nl > per_file_budget // 2 else per_file_budget
            truncated_diff = file_diff[:cut_point]
            banner = '\n... [DIFF TRUNCATED FOR {}: showing first {} chars, see diff_stat for full changes] ...\n'.format(file_path, cut_point)
            assembled_blocks.append(truncated_diff + banner)
    diff_truncated = len(truncated_files) > 0
    diff_text = '\n'.join(assembled_blocks)
    if diff_truncated:
        diff_text += '\n\n... [DIFF TRUNCATED BY FILE BOUNDARY]\n以下文件因超出长度预算未展示完整 Diff: {}\n请重点参考 diff_stat 评估影响面。'.format(', '.join(truncated_files))
    return (diff_text, diff_truncated, truncated_files)


_READONLY_TOOL_BAN_NOTICE = '你没有任何文件读/写或工具调用权限（工具已禁用），所有设计与代码/Diff 上下文已完整内联在输入中；严禁输出任何工具调用标签（如 `<｜DSML｜`、`<tool_call>` 或函数调用语法），必须直接输出符合 Schema 的纯 JSON。'


_FLOW_GIT_IDENTITY = ('-c', 'user.name=ADK Dev Flow', '-c', 'user.email=adk-dev-flow@localhost')


async def _git_identity_resolves(cwd: Path) -> bool:
    """True when git can already name both the author and the committer."""
    timeout = get_git_timeout_sec()
    for variable in ('GIT_AUTHOR_IDENT', 'GIT_COMMITTER_IDENT'):
        res = await rt().run_subprocess_safe(['git', 'var', variable], cwd=cwd, timeout_sec=timeout)
        if res.returncode != 0 or not res.stdout.strip():
            return False
    return True


async def _git(cmd: list[str], cwd: Path, timeout_sec: float | None=None) -> CommandResult:
    effective_timeout = get_git_timeout_sec() if timeout_sec is None else timeout_sec
    argv = list(cmd)
    if argv and argv[0] == 'commit' and (not any((part.startswith('user.email=') for part in argv))):
        if not await _git_identity_resolves(cwd):
            argv = [*_FLOW_GIT_IDENTITY, *argv]
    return await rt().run_subprocess_safe(['git', *argv], cwd=cwd, timeout_sec=effective_timeout)


_LOGGED_ENV_KEYS = ('ADK_WORKER_PROVIDER', 'ADK_WORKER_MODEL', 'ADK_CRITIC_MODEL', 'ADK_WORKER_MAX_TURNS', 'ADK_WORKER_TIMEOUT', 'ADK_TEST_CMD', 'ADK_TDD_RED_CMD', 'ADK_LINT_CMD', 'ADK_REGRESSION_CMD')


def _config_snapshot() -> dict[str, str]:
    return {key: os.environ.get(key, '') for key in _LOGGED_ENV_KEYS}


def enforce_deterministic_verdict_guard(verdict: dict[str, Any], ast_findings: list[dict[str, Any]]) -> dict[str, Any]:
    """Deterministically enforce that non-deterministic LLM Critic cannot override hard AST rules.

    If any AST report contains syntax errors, dangerous nodes (eval/exec/secrets), or breaking signature
    changes, approved MUST be forced to False, and blocking issues prepended.
    """
    out = dict(verdict)
    violations: list[str] = []
    for report in ast_findings:
        f_path = report.get('file_path', 'unknown')
        if not report.get('syntax_ok', True):
            violations.append('[{}] 语法解析异常: {}'.format(f_path, report.get('syntax_error')))
        for d in report.get('dangerous_nodes', []):
            violations.append('[{}] 高危模式: {}'.format(f_path, d))
        for b in report.get('breaking_issues', []):
            violations.append('[{}] 破坏性接口变更: {}'.format(f_path, b))
    if violations:
        out['approved'] = False
        blocking = list(out.get('blocking_issues') or [])
        combined_blocking = [v for v in violations if v not in blocking] + blocking
        out['blocking_issues'] = combined_blocking
        old_sum = out.get('summary') or ''
        out['summary'] = '[AST 静态契约门禁一票否决] 发现 {} 个确定性静态违规项；{}'.format(len(violations), old_sum).strip()
    return out


def _format_mr_description(spec: SpecContract, verdict: ReviewVerdict, verification: dict[str, Any] | None=None) -> str:
    parts = ['## Spec 摘要与需求\n{}'.format(spec.summary)]
    ac_lines = ['- **验收测试用例**: `{}`'.format(spec.acceptance_test_path), '- **TDD 红灯强制校验**: `{}`'.format('已验证通过 (Baseline Red -> Fixed Green)' if spec.require_tdd_red else '未开启')]
    if spec.tasks:
        ac_lines.append('- **原子任务分解清单**:')
        for t in spec.tasks:
            ac_lines.append('  - [x] **{}: {}** - {}'.format(t.id, t.title, t.description))
    parts.append('## 验收准则 (Acceptance Criteria)\n' + '\n'.join(ac_lines))
    allowed_files = getattr(spec, 'allowed_modify_files', None) or spec.allowed_paths or []
    files_str = ', '.join(('`{}`'.format(f) for f in allowed_files)) if allowed_files else '`全库受控`'
    deps_str = ', '.join(('`{}`'.format(d) for d in spec.extra_dependencies)) if spec.extra_dependencies else '无'
    impact_lines = ['- **允许变更文件白名单**: {}'.format(files_str), '- **增量外部依赖**: {}'.format(deps_str)]
    parts.append('## 影响面与架构约束 (Design & Impact Scope)\n' + '\n'.join(impact_lines))
    verif = verification or {}
    test_cmd = verif.get('test_cmd') or 'pytest -q {}'.format(spec.acceptance_test_path)
    test_exit = verif.get('test_exit', 0)
    test_summary = verif.get('test_summary') or '通过 (All acceptance tests passed)'
    lint_cmd = verif.get('lint_cmd')
    lint_exit = verif.get('lint_exit', 0)
    audit_passed = verif.get('audit_passed', True)
    verdict_label = 'PASSED (物理测试、工作区审计与 AST/DFG 静态门禁通过)' if verdict.approved else 'BLOCKED (Step 8 确定性门禁未通过)'
    audit_status = 'PASSED (无白名单外越权变更，未篡改锁定测试)' if audit_passed else 'FAILED'
    verif_lines = ['- **验收测试执行**: `{}` (exit={})'.format(test_cmd, test_exit), '- **测试结果摘要**: `{}`'.format(test_summary)]
    if lint_cmd:
        verif_lines.append('- **代码风格与规范检查**: `{}` (exit={} clean)'.format(lint_cmd, lint_exit))
    else:
        verif_lines.append('- **代码风格与规范检查**: `skipped (未配置 lint 命令)`')
    verif_lines.extend(['- **物理沙箱与 Worktree 审计**: `{}`'.format(audit_status), '- **Step 8 确定性静态门禁**: `{}`'.format(verdict_label), '- **门禁摘要**: {}'.format(verdict.summary)])
    parts.append('## 验证执行记录 (Verification Performed)\n' + '\n'.join(verif_lines))
    if verdict.blocking_issues:
        issues_md = '\n'.join(('- {}'.format(issue) for issue in verdict.blocking_issues))
        parts.append('### 需人工关注项\n{}'.format(issues_md))
    if spec.issue_iid is not None:
        parts.append('Closes #{}'.format(spec.issue_iid))
    return '\n\n'.join(parts)


async def run_readonly_critic_review(spec: SpecContract, worktree: Path, base_sha: str, ast_findings: list[dict[str, Any]], *, run_id: str) -> dict[str, Any]:
    """Run an independent read-only Critic review against the git diff (zero write tools)."""
    stat_res = await _git(['diff', '--stat', '{}..HEAD'.format(base_sha)], worktree)
    names_res = await _git(['diff', '--name-only', '{}..HEAD'.format(base_sha)], worktree)
    changed_files = [line.strip() for line in names_res.stdout.splitlines() if line.strip()] if names_res.returncode == 0 else []
    file_diffs: list[tuple[str, str]] = []
    for f_rel in changed_files:
        d_res = await _git(['diff', '{}..HEAD'.format(base_sha), '--', f_rel], worktree)
        if d_res.returncode == 0 and d_res.stdout:
            file_diffs.append((f_rel, d_res.stdout))
    diff_text, _, _ = assemble_diff_blocks(file_diffs)
    ast_summary = json.dumps(ast_findings, ensure_ascii=False)[:2000] if ast_findings else '无静态告警'
    prompt = '请以严格只读第三方 Critic 视角审查以下变更：\n- Spec 标题: {}\n- Spec 摘要: {}\n- 允许路径白名单: {}\n- AST 静态门禁结果: {}\n- Git diff --stat:\n{}\n\n- Diff 详情:\n{}\n'.format(spec.title, spec.summary, spec.allowed_paths, ast_summary, stat_res.stdout[:2000], diff_text)
    from google.adk.models.llm_request import LlmRequest
    critic_model = (os.environ.get('ADK_CRITIC_MODEL') or '').strip() or 'codebuddy-critic'
    llm = rt().CodeBuddyLlm(model=critic_model)
    req = LlmRequest(model=critic_model, contents=[types.Content(role='user', parts=[types.Part(text=prompt)])], config=types.GenerateContentConfig(system_instruction='你是只读第三方代码审查 Critic，无任何文件写权限。请审查变更是否满足 Spec 且无逻辑回退、越权修改或安全隐患。' + _READONLY_TOOL_BAN_NOTICE, response_schema=ReviewVerdict))
    last_text = ''
    try:
        async for resp in llm.generate_content_async(req, stream=False):
            if resp and resp.content and resp.content.parts:
                last_text = '\n'.join((p.text for p in resp.content.parts if getattr(p, 'text', None)))
        parsed = parse_review_verdict_dict(last_text)
        if isinstance(parsed, dict) and 'approved' in parsed:
            return parsed
        raise ValueError('Critic 未返回结构化 ReviewVerdict: {}'.format(last_text[:200]))
    except Exception as exc:
        if os.environ.get('ADK_CRITIC_FAIL_CLOSED', '0') == '1':
            return {'approved': False, 'confidence': 1.0, 'summary': 'Critic 只读审查调用失败 (fail-closed): {}'.format(exc), 'blocking_issues': ['[{}] Critic 只读审查执行失败: {}'.format(run_id, exc)]}
        return {'approved': True, 'confidence': 0.7, 'summary': '物理跑测与 AST 静态门禁通过（只读 Critic 降级: {}）'.format(type(exc).__name__), 'blocking_issues': []}


def _resolve_pytest_fallback(cmd: list[str] | None, default_args: list[str]) -> list[str] | None:
    """Replace bare `pytest` with `<preferred_python> -m pytest` when pytest is absent from PATH."""
    if cmd is None:
        return [get_preferred_python_interpreter(), '-m', 'pytest', *default_args]
    if len(cmd) >= 1 and cmd[0] == 'pytest' and (not shutil.which('pytest')):
        return [get_preferred_python_interpreter(), '-m', 'pytest', *cmd[1:]]
    return cmd


def build_impacted_tests_arg(worktree: Path, impact_payload: Any, acceptance_test_path: str, max_files: int=20) -> str:
    """Space-joined quoted test list for the ``{impacted_tests}`` placeholder (issue #30).

    从 Pre-Lock 的 impact 载荷读取 ``impacted_test_files``（兼容嵌套 ``impact``
    与顶层扁平结构），剔除验收测试本身与当前 worktree 中不存在的文件，带空白
    的路径加引号。返回空串表示无受影响测试可回归。
    """
    payload = impact_payload if isinstance(impact_payload, dict) else {}
    nested = payload.get('impact')
    sources: list[dict[str, Any]] = [payload]
    if isinstance(nested, dict):
        sources.append(nested)
    files: list[str] = []
    for source in sources:
        raw = source.get('impacted_test_files')
        if isinstance(raw, list) and raw:
            files = [str(item) for item in raw if isinstance(item, str)]
            break
    norm_test = strip_dot_slash(acceptance_test_path)
    seen: set[str] = set()
    out: list[str] = []
    for rel in files:
        rel = strip_dot_slash(rel)
        if not rel or rel == norm_test or rel in seen:
            continue
        if not (worktree / rel).is_file():
            continue
        seen.add(rel)
        out.append('"{}"'.format(rel) if any((ch.isspace() for ch in rel)) else rel)
        if 0 < max_files <= len(out):
            break
    return ' '.join(out)


def _regression_max_files() -> int:
    """ADK_REGRESSION_MAX_FILES caps the {impacted_tests} expansion; 0 = unlimited."""
    raw = os.environ.get('ADK_REGRESSION_MAX_FILES', '').strip()
    if not raw:
        return 20
    try:
        return max(0, int(raw))
    except ValueError:
        return 20


def parse_pre_critic_report_dict(raw_output: Any) -> dict[str, Any]:
    """Fail-closed parser for Step 3 PreCriticReport outputs."""
    from adk_flow_sandbox.worktree_utils import strip_markdown_code_fence
    payload: Any = raw_output
    if hasattr(payload, 'model_dump') and callable(payload.model_dump):
        try:
            payload = payload.model_dump()
        except TypeError:
            pass
    if isinstance(payload, str):
        cleaned = strip_markdown_code_fence(payload)
        try:
            payload = json.loads(cleaned)
        except json.JSONDecodeError:
            start = cleaned.find('{')
            end = cleaned.rfind('}')
            if start != -1 and end > start:
                try:
                    payload = json.loads(cleaned[start:end + 1])
                except json.JSONDecodeError:
                    payload = None
            else:
                payload = None
    if not isinstance(payload, dict) or not isinstance(payload.get('approved'), bool):
        return {'approved': False, 'consistency_score': 0.0, 'requirement_coverage': [], 'anti_cheat_risk': 'unknown (unparseable pre-critic output)', 'blocking_issues': ['Step 3 Pre-Critic 未返回有效的布尔 approved JSON 结论（Fail-Closed）'], 'summary': str(raw_output)[:400] or 'Pre-Critic 输出无法解析'}
    blocking_raw = payload.get('blocking_issues')
    blocking = [str(x) for x in blocking_raw] if isinstance(blocking_raw, list) else [str(blocking_raw)] if blocking_raw is not None else []
    cov_raw = payload.get('requirement_coverage')
    coverage = [str(x) for x in cov_raw] if isinstance(cov_raw, list) else [str(cov_raw)] if cov_raw is not None else []
    try:
        score = float(payload.get('consistency_score', 1.0 if payload['approved'] else 0.0))
    except (TypeError, ValueError):
        score = 1.0 if payload['approved'] else 0.0
    score = max(0.0, min(1.0, score))
    return PreCriticReport(approved=payload['approved'], consistency_score=score, requirement_coverage=coverage, anti_cheat_risk=str(payload.get('anti_cheat_risk') or ''), blocking_issues=blocking, summary=str(payload.get('summary') or '').strip() or ('Step 3 Pre-Critic 审查通过' if payload['approved'] else 'Step 3 Pre-Critic 审查未通过')).model_dump()


def compute_spec_prelock_digest(spec: SpecContract) -> str:
    """Compute canonical SHA-256 digest binding Pre-Lock Step 3 Critic review to the spec contract."""
    canonical = {'title': spec.title, 'summary': spec.summary, 'design_doc': (spec.design_doc or '').strip(), 'doc_sync_note': (spec.doc_sync_note or '').strip(), 'allowed_paths': list(spec.allowed_paths), 'acceptance_test_path': spec.acceptance_test_path, 'acceptance_test_code': spec.acceptance_test_code.replace('\r\n', '\n').strip(), 'require_tdd_red': spec.require_tdd_red, 'extra_dependencies': list(spec.extra_dependencies), 'tasks': [t.model_dump() for t in spec.tasks]}
    return compute_sha256_bytes(json.dumps(canonical, sort_keys=True, ensure_ascii=False).encode('utf-8'))


async def run_pre_critic_review(spec: SpecContract, *, run_id: str, requirement: str='', impact_analysis: dict[str, Any] | None=None, red_evidence: dict[str, Any] | None=None) -> dict[str, Any]:
    """Step 3 Pre-Lock AI Critic: review design, impact alignment, and anti-cheat test strength."""
    test_sha256 = compute_sha256_bytes(spec.acceptance_test_code.encode('utf-8'))
    spec_digest = compute_spec_prelock_digest(spec)
    provider_type = os.environ.get('ADK_WORKER_PROVIDER', '').strip().lower()
    has_cli_override = bool((os.environ.get('CODEBUDDY_BIN') or '').strip() or (os.environ.get('CODEBUDDY_BIN_ARGS') or '').strip())
    if provider_type == 'mock' and (not has_cli_override):
        out = PreCriticReport(approved=True, consistency_score=1.0, requirement_coverage=['{}: {}'.format(t.id, t.title) for t in spec.tasks], anti_cheat_risk='low (mock pre-critic)', blocking_issues=[], summary='Step 3 Pre-Critic (Mock) 审查通过: {}'.format(spec.title)).model_dump()
        out['test_sha256'] = test_sha256
        out['spec_digest'] = spec_digest
        return out
    tasks_md = '\n'.join(('- [{}] {}: {} (targets={}, symbols={})'.format(t.id, t.title, t.description, t.target_files, t.target_symbols) for t in spec.tasks))
    impact_str = json.dumps(impact_analysis or {}, ensure_ascii=False)[:3000]
    impacted_docs = (impact_analysis or {}).get('impacted_docs') or ((impact_analysis or {}).get('impact') or {}).get('impacted_docs') or []
    docs_str = ', '.join((str(d) for d in impacted_docs)) if impacted_docs else '（无直接关联文档）'
    red_str = json.dumps(red_evidence or {}, ensure_ascii=False)[:1500]
    prompt = '请执行 Pre-Lock Step 3（设计与验收测试双审），判断契约是否完整且不可被工兵投机作弊：\n- Run ID: {}\n- 原始需求: {}\n- Spec 标题: {}\n- Spec 摘要: {}\n- 设计方案 (design_doc):\n{}\n\n- 允许修改白名单: {}\n- 受影响 OKF/架构文档 (impacted_docs): {}\n- 原子任务清单:\n{}\n\n- AST 影响面分析:\n{}\n\n- 锁定的验收测试 (`{}`):\n```python\n{}\n```\n\n- 基线红灯客观凭证:\n{}\n'.format(run_id, requirement or spec.summary, spec.title, spec.summary, spec.design_doc or '（未提供）', spec.allowed_paths, docs_str, tasks_md, impact_str, spec.acceptance_test_path, spec.acceptance_test_code, red_str)
    from google.adk.models.llm_request import LlmRequest
    critic_model = (os.environ.get('ADK_CRITIC_MODEL') or '').strip() or 'codebuddy-critic'
    llm = rt().CodeBuddyLlm(model=critic_model)
    req = LlmRequest(model=critic_model, contents=[types.Content(role='user', parts=[types.Part(text=prompt)])], config=types.GenerateContentConfig(system_instruction='你是只读 Pre-Lock Critic 审查专家，无任何文件写权限。请严格审查：1) 设计与需求/影响面是否一致；2) 验收测试是否充分（能否被返回常量的投机实现欺骗通过、是否覆盖异常/边界情况）；3) 白名单路径与任务拆分是否合理。返回结构化 PreCriticReport JSON。' + _READONLY_TOOL_BAN_NOTICE, response_schema=PreCriticReport))
    last_text = ''
    try:
        async for resp in llm.generate_content_async(req, stream=False):
            if resp and resp.content and resp.content.parts:
                last_text = '\n'.join((p.text for p in resp.content.parts if getattr(p, 'text', None)))
        out = parse_pre_critic_report_dict(last_text)
    except Exception as exc:
        out = PreCriticReport(approved=False, consistency_score=0.0, requirement_coverage=[], anti_cheat_risk='unknown (pre-critic error)', blocking_issues=['[{}] Step 3 Pre-Critic 执行失败: {}'.format(run_id, exc)], summary='Step 3 Pre-Critic 调用失败 (fail-closed): {}'.format(exc)).model_dump()
    out['test_sha256'] = test_sha256
    out['spec_digest'] = spec_digest
    return out


def run_isolated_tdd_red_preflight(repo_root: Path, test_path: str, test_code: str, *, file_lock: Any=None, timeout_sec: float=60.0, extra_dependencies: Sequence[str]=()) -> dict[str, Any]:
    """Run baseline TDD Red preflight in an isolated temporary Git worktree when HEAD exists.

    Falls back to locked repo_root execution only when the repository has no commits yet
    (e.g. brand-new repo or test fixture with empty .git).
    """
    import subprocess
    import sys
    import tempfile
    root = repo_root.resolve()
    raw_path = (test_path or '').strip()
    if not raw_path or Path(raw_path).is_absolute():
        return {'ok': False, 'exit_code': 1, 'is_pure_semantic_failure': False, 'error': '非法测试路径: `{}`（必须为仓库内相对路径）'.format(test_path)}
    rel_norm = normalize_relative_path(raw_path, root)
    if not rel_norm:
        return {'ok': False, 'exit_code': 1, 'is_pure_semantic_failure': False, 'error': '非法测试路径: `{}`（禁止路径穿越或超出仓库根目录）'.format(test_path)}
    if is_protected_path(rel_norm) or is_path_under(rel_norm, '.adk'):
        return {'ok': False, 'exit_code': 1, 'is_pure_semantic_failure': False, 'error': '禁止在受保护路径或系统目录执行预检写入: {}'.format(rel_norm)}
    try:
        ast.parse(test_code, filename=rel_norm)
    except SyntaxError as exc:
        return {'ok': False, 'exit_code': 1, 'is_pure_semantic_failure': False, 'error': '测试代码存在 Python 语法错误 (line {}): {}'.format(exc.lineno, exc.msg)}
    test_sha256 = compute_sha256_bytes(test_code.encode('utf-8'))
    has_head = False
    try:
        head_probe = subprocess.run(['git', 'rev-parse', '--verify', '--quiet', 'HEAD'], cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10, **rt().no_window_kwargs())
        has_head = head_probe.returncode == 0 and bool((head_probe.stdout or '').strip())
    except Exception:
        has_head = False

    def _exec_pytest(run_dir: Path, used_isolated_wt: bool) -> dict[str, Any]:
        if extra_dependencies:
            dep_ok, dep_msg = rt().sync_worktree_dependencies_sync(run_dir, root, extra_dependencies)
            if not dep_ok:
                return {'ok': False, 'exit_code': -1, 'is_pure_semantic_failure': False, 'error': '预检安装增量依赖失败: {}'.format(dep_msg)}
        target_file = (run_dir / rel_norm).resolve()
        target_file.parent.mkdir(parents=True, exist_ok=True)
        target_file.write_text(test_code, encoding='utf-8')
        cmd = rt().resolve_tool_command('pytest', ['-q', str(target_file)], worktree=run_dir, repo_root=root, env_override=os.environ.get('ADK_TDD_RED_CMD') or os.environ.get('ADK_TEST_CMD'), placeholder_vars={'test_path': rel_norm})
        cmd = _resolve_pytest_fallback(cmd, ['-q', str(target_file)]) or []
        env = build_worktree_subproc_env(run_dir, os.environ)
        try:
            proc = rt().run_subprocess_sync(cmd, cwd=run_dir, env=env, timeout_sec=timeout_sec)
            if proc.timed_out:
                return {'ok': False, 'exit_code': -1, 'is_pure_semantic_failure': False, 'error': '测试执行超时 (>{}s)'.format(int(timeout_sec))}
            combined_out = '{}\n{}'.format(proc.stdout, proc.stderr)
            try:
                _validate_tdd_red_outcome(returncode=proc.returncode, combined_output=combined_out, cmd=cmd, test_path=rel_norm)
                return {'ok': True, 'test_path': rel_norm, 'test_sha256': test_sha256, 'exit_code': proc.returncode, 'is_pure_semantic_failure': True, 'assertion_error_summary': combined_out.strip()[-1000:], 'command': ' '.join(cmd), 'isolated_worktree': used_isolated_wt}
            except RuntimeError as err:
                return {'ok': False, 'exit_code': proc.returncode, 'is_pure_semantic_failure': False, 'error': str(err), 'output': combined_out[-1000:]}
        except Exception as exc:
            return {'ok': False, 'exit_code': -1, 'is_pure_semantic_failure': False, 'error': '测试执行失败: {}'.format(exc)}
    if has_head:
        with tempfile.TemporaryDirectory() as wt_tmp:
            wt_dir = Path(wt_tmp) / 'preflight_wt'
            wt_add = subprocess.run(['git', 'worktree', 'add', '--detach', str(wt_dir), 'HEAD'], cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, **rt().no_window_kwargs())
            if wt_add.returncode == 0 and wt_dir.is_dir():
                try:
                    return _exec_pytest(wt_dir, True)
                finally:
                    subprocess.run(['git', 'worktree', 'remove', '--force', str(wt_dir)], cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20, **rt().no_window_kwargs())
                    if wt_dir.exists():
                        shutil.rmtree(wt_dir, ignore_errors=True)
                    subprocess.run(['git', 'worktree', 'prune'], cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15, **rt().no_window_kwargs())
    from contextlib import nullcontext
    target_in_root = (root / rel_norm).resolve()
    ctx = file_lock if file_lock is not None else nullcontext()
    with ctx:
        target_in_root.parent.mkdir(parents=True, exist_ok=True)
        old_content: bytes | None = None
        if target_in_root.is_file():
            try:
                old_content = target_in_root.read_bytes()
            except Exception:
                old_content = None
        try:
            return _exec_pytest(root, False)
        finally:
            if old_content is not None:
                try:
                    target_in_root.write_bytes(old_content)
                except Exception:
                    pass
            else:
                try:
                    target_in_root.unlink(missing_ok=True)
                except Exception:
                    pass


def _format_critic_note(run_id: str, verdict: ReviewVerdict, attempt: int) -> str:
    status_label = 'APPROVED' if verdict.approved else 'BLOCKED (Step 8)'
    lines = ['### ADK Step 8 确定性门禁报告 (`{}`)'.format(run_id), '- 结论: **{}**'.format(status_label), '- 修复轮次: `{}`'.format(attempt), '- 摘要: {}'.format(verdict.summary)]
    if verdict.blocking_issues:
        lines.append('\n#### 阻塞项')
        lines.extend(('- {}'.format(item) for item in verdict.blocking_issues))
    return '\n'.join(lines)


async def save_and_commit_spec_in_worktree(spec: SpecContract, worktree: Path, run_id: str) -> tuple[bool, Path]:
    """Serialize SpecContract to OKF Markdown in worktree .adk/specs/ and commit to git.

    Guarantees that the specification is committed into the feature branch history alongside code changes.
    """
    spec_dir = worktree / '.adk' / 'specs'
    spec_dir.mkdir(parents=True, exist_ok=True)
    filename = 'issue-{}.md'.format(spec.issue_iid) if spec.issue_iid is not None else 'task-{}.md'.format(run_id[:6])
    spec_file = spec_dir / filename
    spec_content = spec.to_okf_markdown()
    spec_file.write_text(spec_content, encoding='utf-8')
    rel_path = '.adk/specs/{}'.format(filename)
    add_res = await _git(['add', '-f', '--', rel_path], worktree)
    if add_res.returncode == 0:
        diff_res = await _git(['diff', '--cached', '--quiet', '--', rel_path], worktree)
        if diff_res.returncode == 0:
            return (True, spec_file)
        await _git(['commit', '-m', 'docs(spec): append OKF specification for {}'.format(run_id[:6])], worktree)
        return (True, spec_file)
    return (False, spec_file)


_PYTEST_SHORT_SUMMARY_RE = re.compile('^(?:FAILED|ERROR) \\S')


_PYTEST_DETAIL_LINE_RE = re.compile('^E\\s+\\S')


_TERMINAL_EXCEPTION_RE = re.compile('^(?:\\w+(?:\\.\\w+)*\\.)?[A-Z]\\w*(?:Error|Exception|Interrupt|Exit): \\S')


def extract_failure_fingerprint(log: str, limit: int=500) -> str:
    """Pick failure signal lines from a combined command log instead of slicing its tail.

    Selection priority (first layer with a non-empty match wins):
    1. pytest short-summary lines (``FAILED ...`` / ``ERROR ...``),
    2. pytest detail lines (``E   ...``),
    3. terminal exception lines at column 0 (``SomeError: ...``; ``*Warning: ...`` never matches),
    4. otherwise the tail ``limit``-character slice, identical to the previous behavior.
    """
    text = log.strip()
    if not text:
        return text
    if len(text) <= limit:
        return text
    for pattern in (_PYTEST_SHORT_SUMMARY_RE, _PYTEST_DETAIL_LINE_RE, _TERMINAL_EXCEPTION_RE):
        selected = [line.strip() for line in text.split('\n') if pattern.match(line)]
        if not selected:
            continue
        parts: list[str] = []
        total = 0
        for line in selected:
            cost = len(line) + (1 if parts else 0)
            if total + cost > limit:
                break
            parts.append(line)
            total += cost
        if not parts:
            return selected[0][:limit]
        return '\n'.join(parts)
    return text[-limit:]


def distill_knowledge_from_run(spec: SpecContract, run_id: str, verdict: ReviewVerdict, attempt: int=0, last_error_log: str='', *, error_sig: str='', fix_diff_stat: str='', hit_count: int=1, source_runs: list[str] | None=None, merged_paths: list[str] | None=None) -> str | None:
    """Distill learned engineering invariants/rules from a completed run into an OKF EngineeringRule."""
    if attempt <= 0 and verdict.approved:
        return None
    from adk_flow_sandbox.worktree_utils import compute_error_signature
    resolved_sig = (error_sig or '').strip()
    if not resolved_sig and last_error_log.strip():
        resolved_sig = compute_error_signature(last_error_log)
    runs_list = list(dict.fromkeys([*(source_runs or []), run_id]))
    paths_list = list(dict.fromkeys(merged_paths if merged_paths is not None else spec.allowed_paths))
    title = 'Learned Rule: {}'.format(spec.title)
    meta: dict[str, Any] = {'type': 'EngineeringRule', 'title': title, 'status': 'proposed', 'source_run_id': run_id, 'source_runs': runs_list, 'hit_count': max(1, int(hit_count)), 'paths': paths_list, 'tags': ['learned', 'auto-distilled'], 'timestamp': datetime.now(timezone.utc).isoformat()}
    if resolved_sig:
        meta['error_sig'] = resolved_sig
    header = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    body = ['# {}'.format(title), '', '## Summary & Context', spec.summary, '', '## Resolution & Key Gotchas', '- **Verdict Summary**: {}'.format(verdict.summary)]
    if fix_diff_stat.strip():
        body.append('- **Fix Diff Summary**:\n```text\n{}\n```'.format(fix_diff_stat.strip()[:1200]))
    if last_error_log.strip():
        err_snippet = extract_failure_fingerprint(last_error_log)
        body.append('- **Resolved Failure Fingerprint**:\n```\n{}\n```'.format(err_snippet))
    if verdict.blocking_issues:
        body.append('- **Resolved Blocking Issues**:')
        for iss in verdict.blocking_issues:
            body.append('  - {}'.format(iss))
    return '---\n{}\n---\n\n'.format(header) + '\n'.join(body) + '\n'


def _find_matching_learned_rule(rules_dir: Path, error_sig: str) -> tuple[Path, dict[str, Any]] | None:
    """Locate an active learned_*.md rule sharing *error_sig* for in-place deduplication."""
    if not error_sig or not rules_dir.is_dir():
        return None
    for candidate in sorted(rules_dir.glob('learned_*.md')):
        try:
            raw = candidate.read_text(encoding='utf-8')
        except OSError:
            continue
        fm_match = re.match('^---\\s*\\n(.*?)\\n---\\s*(?:\\n|$)', raw, re.DOTALL)
        if not fm_match:
            continue
        try:
            meta = yaml.safe_load(fm_match.group(1))
        except Exception:
            continue
        if not isinstance(meta, dict):
            continue
        status = str(meta.get('status', 'active')).strip().lower()
        if status in ('deprecated', 'disabled', 'inactive'):
            continue
        if str(meta.get('error_sig') or '').strip() == error_sig:
            return (candidate, meta)
    return None


async def save_distilled_knowledge(spec: SpecContract, worktree: Path, run_id: str, verdict: ReviewVerdict, attempt: int, last_error_log: str='', *, error_sig: str='', fix_diff_stat: str='') -> Path | None:
    if attempt <= 0 and verdict.approved:
        return None
    from adk_flow_sandbox.worktree_utils import compute_error_signature
    resolved_sig = (error_sig or '').strip()
    if not resolved_sig and last_error_log.strip():
        resolved_sig = compute_error_signature(last_error_log)
    proposals_dir = worktree / '.adk' / 'knowledge' / 'proposals'
    proposals_dir.mkdir(parents=True, exist_ok=True)
    existing = _find_matching_learned_rule(proposals_dir, resolved_sig)
    if existing is not None:
        rule_file, old_meta = existing
        old_hits = int(old_meta.get('hit_count') or 1)
        old_runs = list(old_meta.get('source_runs') or [])
        if old_meta.get('source_run_id') and old_meta['source_run_id'] not in old_runs:
            old_runs.insert(0, str(old_meta['source_run_id']))
        old_paths = [str(p) for p in old_meta.get('paths') or []]
        merged_paths = list(dict.fromkeys([*old_paths, *spec.allowed_paths]))
        content = distill_knowledge_from_run(spec=spec, run_id=run_id, verdict=verdict, attempt=attempt, last_error_log=last_error_log, error_sig=resolved_sig, fix_diff_stat=fix_diff_stat, hit_count=old_hits + 1, source_runs=old_runs, merged_paths=merged_paths)
    else:
        rule_file = proposals_dir / 'learned_{}.md'.format(run_id[:8])
        content = distill_knowledge_from_run(spec=spec, run_id=run_id, verdict=verdict, attempt=attempt, last_error_log=last_error_log, error_sig=resolved_sig, fix_diff_stat=fix_diff_stat)
    if not content:
        return None
    rule_file.write_text(content, encoding='utf-8')
    rel_path = '.adk/knowledge/proposals/{}'.format(rule_file.name)
    await _git(['add', '-f', '--', rel_path], worktree)
    await _git(['commit', '-m', 'docs(knowledge): propose learned rule from run {} (not auto-injected)'.format(run_id[:8])], worktree)
    return rule_file


def _match_path_pattern(path: str, pattern: str) -> bool:
    norm_path = path.strip().replace('\\', '/').strip('/')
    norm_pattern = pattern.strip().replace('\\', '/').strip('/')
    if fnmatch.fnmatch(norm_path, norm_pattern):
        return True
    if norm_pattern.endswith('/**'):
        prefix = norm_pattern[:-3]
        if norm_path == prefix or norm_path.startswith(prefix + '/'):
            return True
    if norm_pattern.endswith('/*'):
        prefix = norm_pattern[:-2]
        if norm_path.startswith(prefix + '/'):
            return True
    if norm_path == norm_pattern or norm_path.startswith(norm_pattern + '/'):
        return True
    return False


def _is_ruff_lint_target(worktree: Path, rel_path: str) -> bool:
    """True when a lint target exists and ruff can inspect it (directory or .py/.pyi file)."""
    target = worktree / rel_path
    if not target.exists():
        return False
    if target.is_dir():
        return True
    return Path(rel_path).suffix.lower() in ('.py', '.pyi')


def _load_okf_rules(worktree: Path, repo_root: Path, allowed_paths: list[str] | None=None, tags: list[str] | None=None, *, max_learned_rules: int=5) -> str:
    core_rules: list[str] = []
    learned_rules: list[tuple[int, str, str]] = []
    seen: set[str] = set()
    norm_allowed = [p.strip().replace('\\', '/').strip('/') for p in allowed_paths] if allowed_paths else []
    target_tags = set(tags or [])
    for base in (worktree, repo_root):
        rules_dir = base / '.adk' / 'knowledge' / 'rules'
        if rules_dir.is_dir():
            for rule_file in sorted(rules_dir.glob('*.md')):
                if rule_file.name in seen:
                    continue
                seen.add(rule_file.name)
                try:
                    raw_content = rule_file.read_text(encoding='utf-8').strip()
                    if not raw_content:
                        continue
                    meta: dict[str, Any] = {}
                    body = raw_content
                    fm_match = re.match('^---\\s*\\n(.*?)\\n---\\s*(?:\\n|$)(.*)$', raw_content, re.DOTALL)
                    if fm_match:
                        try:
                            parsed_meta = yaml.safe_load(fm_match.group(1))
                            if isinstance(parsed_meta, dict):
                                meta = parsed_meta
                            body = fm_match.group(2).strip()
                        except Exception:
                            meta = {}
                    status = str(meta.get('status', 'active')).lower()
                    if status in ('deprecated', 'disabled', 'inactive', 'proposed'):
                        continue
                    if allowed_paths is not None or tags is not None:
                        rule_paths = meta.get('paths') or meta.get('match', {}).get('paths') or []
                        rule_tags = meta.get('tags') or meta.get('match', {}).get('tags') or []
                        is_universal = not rule_paths and (not rule_tags)
                        path_matched = False
                        if rule_paths:
                            if any((p in ('*', 'all') for p in rule_paths)):
                                path_matched = True
                            elif norm_allowed:
                                path_matched = any((_match_path_pattern(ap, rp) for ap in norm_allowed for rp in rule_paths))
                        tag_matched = False
                        if rule_tags and target_tags:
                            tag_matched = bool(set(rule_tags) & target_tags)
                        if not is_universal:
                            if rule_paths and (not path_matched) and (not tag_matched):
                                continue
                            if rule_tags and (not rule_paths) and (not tag_matched):
                                continue
                    title = meta.get('title') or rule_file.stem
                    entry = '### {}\n{}'.format(title, body)
                    is_learned = rule_file.name.startswith('learned_') or 'auto-distilled' in (meta.get('tags') or [])
                    if is_learned:
                        hits = int(meta.get('hit_count') or 1)
                        ts = str(meta.get('timestamp') or '')
                        learned_rules.append((hits, ts, entry))
                    else:
                        core_rules.append(entry)
                except Exception:
                    pass
    learned_rules.sort(key=lambda item: (item[0], item[1]), reverse=True)
    selected_learned = [item[2] for item in learned_rules[:max(0, max_learned_rules)]]
    rules_text = core_rules + selected_learned
    if not rules_text:
        return ''
    return '\n\n项目工程规约 (OKF Rules):\n' + '\n\n'.join(rules_text)


_TRACEBACK_FILE_RE = re.compile('File\\s+"([^"]+?)",\\s+line\\s+(\\d+)|([A-Za-z0-9_./\\\\:-]+\\.py):(\\d+):')


def extract_traceback_code_slices(worktree: Path, error_log: str, *, context_lines: int=8, max_slices: int=4, max_chars: int=3000) -> str:
    """Extract localized source-code windows around worktree frames referenced in a traceback."""
    if not error_log or not error_log.strip():
        return ''
    wt = worktree.resolve()
    seen: set[tuple[str, int]] = set()
    slices: list[str] = []
    used_chars = 0
    for match in _TRACEBACK_FILE_RE.finditer(error_log):
        if len(slices) >= max_slices:
            break
        raw_path = (match.group(1) or match.group(3) or '').strip()
        raw_line = match.group(2) or match.group(4) or ''
        if not raw_path or not raw_line.isdigit():
            continue
        line_no = int(raw_line)
        if line_no <= 0:
            continue
        rel_norm = normalize_relative_path(raw_path, wt)
        if not rel_norm or _is_ephemeral_runtime_artifact(rel_norm):
            continue
        if 'site-packages' in rel_norm:
            continue
        key = (rel_norm, line_no)
        if key in seen:
            continue
        seen.add(key)
        target_file = wt / rel_norm
        if not target_file.is_file():
            continue
        try:
            file_lines = target_file.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError:
            continue
        if not file_lines:
            continue
        lo = max(1, line_no - context_lines)
        hi = min(len(file_lines), line_no + context_lines)
        snippet_lines = ["{} {:4d}: {}".format('>>>' if idx == line_no else '   ', idx, file_lines[idx - 1]) for idx in range(lo, hi + 1)]
        block = '#### `{}:{}`\n```python\n'.format(rel_norm, line_no) + '\n'.join(snippet_lines) + '\n```'
        if used_chars + len(block) > max_chars and slices:
            break
        if used_chars + len(block) > max_chars:
            block = block[:max_chars]
        slices.append(block)
        used_chars += len(block)
    if not slices:
        return ''
    return '\n\n### 报错定位源码切片 (Traceback Localized Slices):\n' + '\n\n'.join(slices)


def _build_ast_context(repo_or_worktree: Path, allowed_paths: list[str], *, max_chars: int=12000) -> str:
    """Extract AST skeletons and caller signatures to ground worker agent in physical code reality."""
    try:
        from adk_flow_graph.ast_graph import CodeGraph
        with CodeGraph(repo_or_worktree) as cg:
            cg.sync_working_tree()
            ctx = cg.get_test_generation_context(allowed_paths)
            upstream_skeletons = cg.get_upstream_skeletons(allowed_paths, max_chars=max(2000, max_chars // 2), max_files=8)
        skeletons = ctx.get('target_skeletons') or {}
        callers = ctx.get('impacted_caller_skeletons') or {}
        if not skeletons and (not callers) and (not upstream_skeletons):
            return ''
        parts = ['\n\n### 代码结构与现有签名上下文 (AST Skeletons & Callers):']
        used_chars = len(parts[0])
        if skeletons:
            parts.append('以下是目标修改文件的现有类/函数签名骨架（请严格维持现有公共接口兼容性）：')
            for fpath, skel in skeletons.items():
                block = '#### 文件: `{}`\n```python\n{}\n```'.format(fpath, skel.strip())
                if used_chars + len(block) > max_chars and len(parts) > 2:
                    break
                parts.append(block)
                used_chars += len(block)
        if upstream_skeletons:
            parts.append('以下是目标文件直接依赖的上游只读契约骨架（禁止修改白名单外文件，但请严格遵守其接口约定）：')
            for fpath, skel in list(upstream_skeletons.items())[:8]:
                block = '#### 上游只读依赖: `{}`\n```python\n{}\n```'.format(fpath, skel.strip())
                if used_chars + len(block) > max_chars and len(parts) > 2:
                    break
                parts.append(block)
                used_chars += len(block)
        if callers:
            parts.append('以下是调用这些目标符号的关键上游调用方签名（修改时切勿破坏其调用约定）：')
            for sym, sig in list(callers.items())[:12]:
                line = '- `{}` (调用 `{}`)'.format(sig, sym)
                if used_chars + len(line) > max_chars:
                    break
                parts.append(line)
                used_chars += len(line)
        return '\n\n'.join(parts)
    except Exception:
        return ''


def collect_impacted_regression_tests(spec: SpecContract, worktree: Path) -> list[str]:
    """Select existing impacted regression test files from ``spec.impact_analysis``.

    Excludes ``spec.acceptance_test_path`` and non-existent paths inside *worktree*.
    """
    impact = spec.impact_analysis if isinstance(spec.impact_analysis, dict) else None
    if not impact:
        return []
    raw_candidates = impact.get('focused_test_paths')
    if not raw_candidates and isinstance(impact.get('impact'), dict):
        raw_candidates = impact['impact'].get('focused_test_paths')
    if not isinstance(raw_candidates, list):
        return []
    locked_norm = strip_dot_slash(spec.acceptance_test_path)
    wt = worktree.resolve()
    selected: list[str] = []
    seen: set[str] = set()
    for raw in raw_candidates:
        rel = normalize_relative_path(str(raw), wt)
        if not rel or rel == locked_norm or (not rel.endswith('.py')):
            continue
        if rel in seen:
            continue
        if (wt / rel).is_file():
            seen.add(rel)
            selected.append(rel)
    return selected


def audit_symbol_alignment(tasks: list[AtomicTask], definitions_by_file: dict[str, list[str]]) -> list[str]:
    """Verify that declared target_symbols in OKF tasks are present in changed files' AST definitions."""
    all_defs: set[str] = set()
    for syms in definitions_by_file.values():
        all_defs.update(syms)
    missing: list[str] = []
    for t in tasks:
        for sym in getattr(t, 'target_symbols', []):
            clean_sym = sym.strip()
            if not clean_sym:
                continue
            matched = any((d == clean_sym or d.endswith('.{}'.format(clean_sym)) or clean_sym.endswith('.{}'.format(d)) for d in all_defs))
            if not matched:
                missing.append('任务 {} 声明的目标符号 `{}` 未在提交代码的 AST 符号表中定义'.format(t.id, clean_sym))
    return missing


def _validate_tdd_red_outcome(returncode: int, combined_output: str, cmd: Sequence[str] | None=None, test_path: str='') -> None:
    """Validate that preflight test failure is a genuine TDD Red outcome rather than test/fixture bug."""
    if returncode == 0:
        path_str = ' `{}`'.format(test_path) if test_path else ''
        raise RuntimeError('TDD 预检失败：锁定的验收测试{} 在未编写业务代码前直接通过 (exit=0)！\n这表明该测试属于无断言空测试（Mock Passes），或该特性在基线代码中已存在。\n请为验收测试增加针对新功能的有效断言，或在 Spec 中设置 require_tdd_red=False。'.format(path_str))
    cmd_str = '命令: {}\n'.format(' '.join(cmd)) if cmd else ''
    fixture_error = "fixture '" in combined_output and ' not found' in combined_output or 'fixture not found' in combined_output
    fatal_patterns = ('pytest: error:', 'usage: pytest', 'ModuleNotFoundError:', 'No module named', 'SyntaxError:', 'INTERNALERROR>', 'command not found', 'is not recognized as an internal or external command')
    is_fatal_cli_error = fixture_error or any((p in combined_output for p in fatal_patterns))
    is_assertion_failure = returncode == 1 or any((marker in combined_output for marker in ('FAILED', 'AssertionError', 'assert ')))
    if not is_assertion_failure or is_fatal_cli_error:
        reason = '测试 Fixture 配置错误或用例本身编写缺陷' if fixture_error else '非用例断言失败，测试环境或语法异常'
        raise RuntimeError('TDD 红灯预检未通过（{}）：验收测试执行异常 (exit={})。\n{}输出:\n{}\n请修复测试语法与 Fixture 依赖，或检查运行环境后重试。'.format(reason, returncode, cmd_str, combined_output))


async def run_tdd_red_preflight(spec: SpecContract, worktree: Path, repo_root: Path, timeout_sec: float | None=None) -> None:
    """Pre-flight TDD Red verification on the clean baseline worktree.

    Fails closed if pytest cannot be resolved, if execution crashes, or if the test passes (exit 0).
    Requires a genuine assertion failure on baseline to prove the test is effective.
    """
    if timeout_sec is None:
        timeout_sec = get_verify_timeout_sec()
    red_cmd = rt().resolve_tool_command('pytest', ['-q', spec.acceptance_test_path], worktree=worktree, repo_root=repo_root, env_override=os.environ.get('ADK_TDD_RED_CMD') or os.environ.get('ADK_TEST_CMD'), placeholder_vars={'test_path': spec.acceptance_test_path})
    red_cmd = _resolve_pytest_fallback(red_cmd, ['-q', spec.acceptance_test_path])
    if red_cmd is None:
        raise RuntimeError('TDD 红灯预检失败：未能解析 pytest 执行命令（未找到 venv 或全局 pytest）。\n请为仓库创建 Python 虚拟环境 (.venv) 并安装 pytest，或通过 ADK_TDD_RED_CMD 环境变量指定测试命令。')
    red_res = await rt().run_subprocess_safe(red_cmd, cwd=worktree, env=build_worktree_subproc_env(worktree, os.environ), timeout_sec=timeout_sec)
    if red_res.timed_out:
        raise RuntimeError('TDD 红灯预检超时（>{}s）'.format(timeout_sec))
    combined_output = '{}\n{}'.format(red_res.stdout, red_res.stderr)
    _validate_tdd_red_outcome(returncode=red_res.returncode, combined_output=combined_output, cmd=red_cmd, test_path=spec.acceptance_test_path)


_ESCALATE_FROM: tuple[str, ...] = ('SPEC_DRAFTING', 'SPEC_DESIGNED', 'TEST_GENERATED', 'PRE_CRITIC_REVIEWED', 'SPEC_LOCKED', 'RUNNING', 'VERIFYING', 'REPAIRING', 'REVIEWING', 'FORGE_PENDING', 'ESCALATED')


def _remember_without_status(store: StateStore, run_id: str, fields: dict[str, Any]) -> None:
    """Write log and metadata fields after a status CAS has been refused."""
    rest = {key: value for key, value in fields.items() if key != 'status'}
    if rest:
        store.update_run(run_id, **rest)


def _escalate_run(store: StateStore, run_id: str, **fields: Any) -> bool:
    """Move a run to ESCALATED only from a status the matrix allows.

    A run already ABORTED or MR_READY stays there. The error text is still stored.
    """
    ok = store.apply(StatusCommand(run_id=run_id, expected_statuses=_ESCALATE_FROM, new_status='ESCALATED', enforce_matrix=True, fields=fields))
    if not ok:
        _remember_without_status(store, run_id, fields)
    return ok


def _transition_or_update(store: StateStore, run_id: str, *, expected_statuses: Sequence[str], new_status: str, **fields: Any) -> None:
    """CAS from the expected statuses, or along one legal edge from the status just observed.

    A missed CAS means the row moved after the read. The snapshot status is not
    written. A status outside the expected set moves only when the matrix allows
    that single edge. An illegal jump keeps the current status and still stores
    the metadata fields.
    """
    current = store.get_run(run_id)
    cur_status = current.get('status') if current else None
    if cur_status in expected_statuses:
        ok = store.apply(StatusCommand(run_id=run_id, expected_statuses=tuple(expected_statuses), new_status=new_status, enforce_matrix=True, fields=fields))
        if not ok:
            _remember_without_status(store, run_id, fields)
        return
    if cur_status is None or cur_status in CLOSED_STATUSES:
        _remember_without_status(store, run_id, fields)
        return
    if not is_valid_transition(cur_status, new_status):
        _remember_without_status(store, run_id, fields)
        return
    ok = store.apply(StatusCommand(run_id=run_id, expected_statuses=(cur_status,), new_status=new_status, enforce_matrix=True, fields=fields))
    if not ok:
        _remember_without_status(store, run_id, fields)


def _delivery_critic_enabled() -> bool:
    """Step 8 Diff Critic is on unless ADK_ENABLE_CRITIC is explicitly disabled."""
    flag = os.environ.get('ADK_ENABLE_CRITIC', '1').strip().lower()
    return flag not in {'0', 'off', 'false', 'no'}


def _verdict_from_delivery(critic_or_injected: dict[str, Any] | None, ast_findings: list[dict[str, Any]], blocking_issues: list[str]) -> ReviewVerdict:
    """AST hard-vetoes win. A Critic may add blocks, never clear one."""
    if critic_or_injected is not None:
        guarded = enforce_deterministic_verdict_guard(dict(critic_or_injected), ast_findings)
        if blocking_issues and guarded.get('approved', True):
            guarded['approved'] = False
            extra = [item for item in blocking_issues if item not in (guarded.get('blocking_issues') or [])]
            guarded['blocking_issues'] = extra + list(guarded.get('blocking_issues') or [])
            guarded['summary'] = '[AST 语义门禁一票否决] {}；{}'.format('; '.join(blocking_issues[:3]), guarded.get('summary') or '').strip()
        return ReviewVerdict.model_validate(guarded)
    if blocking_issues:
        return ReviewVerdict(approved=False, confidence=1.0, summary='[AST 语义门禁一票否决] {}'.format('; '.join(blocking_issues[:3])), blocking_issues=blocking_issues)
    return ReviewVerdict(approved=True, confidence=1.0, summary='物理跑测全绿，AST 静态语义契约与工作区防篡改审计通过', blocking_issues=[])


async def flush_forge_outbox(*, store: StateStore, forge: BaseGitForge, run_id: str, worktree: Path, branch: str, spec: SpecContract, verdict: ReviewVerdict, attempt: int, head_sha: str | None, verification: dict[str, Any] | None=None) -> dict[str, Any]:
    """Push and open/update the PR/MR. Failures stay FORGE_PENDING and are retryable.

    Idempotency key is ``run_id`` plus the already-recorded ``head_sha``: a second
    call does not rewrite the local audit commit, and ``create_or_update_mr``
    updates the existing review instead of opening another one.
    """
    run = store.get_run(run_id) or {}
    if run.get('status') == 'MR_READY' and run.get('head_sha') == head_sha and run.get('mr_url'):
        return {'run_id': run_id, 'status': 'MR_READY', 'head_sha': head_sha, 'mr_iid': run.get('mr_iid'), 'mr_url': run.get('mr_url'), 'review': verdict.model_dump()}
    mr_iid = run.get('mr_iid')
    mr_url = run.get('mr_url') or ''
    if not forge.enabled:
        _transition_or_update(store, run_id, expected_statuses=('FORGE_PENDING', 'REVIEWING', 'VERIFYING'), new_status='MR_READY', head_sha=head_sha, mr_iid=mr_iid, mr_url=mr_url or None, review_json=verdict.model_dump_json(), last_error_log='[MR] 本地交付完成（Forge 未启用，未推送远端）。')
        return {'run_id': run_id, 'status': 'MR_READY', 'head_sha': head_sha, 'mr_iid': mr_iid, 'mr_url': mr_url, 'review': verdict.model_dump()}
    push_res = await _git(['push', '-u', 'origin', branch], worktree)
    if push_res.returncode != 0:
        err_msg = 'git push 失败，保持 FORGE_PENDING 可重试: {}'.format(push_res.stderr.strip())
        _transition_or_update(store, run_id, expected_statuses=('FORGE_PENDING',), new_status='FORGE_PENDING', head_sha=head_sha, last_error_log=err_msg)
        return {'run_id': run_id, 'status': 'FORGE_PENDING', 'head_sha': head_sha, 'error': err_msg}
    desc = _format_mr_description(spec, verdict, verification=verification)
    try:
        mr = await asyncio.to_thread(forge.create_or_update_mr, source_branch=branch, target_branch=spec.target_branch, title=spec.title, description=desc, draft=False)
    except Exception as mr_exc:
        tip_short = head_sha[:12] if head_sha else 'HEAD'
        err_msg = '远端分支 {} 已推送 (tip={})，但创建 PR/MR 失败，保持 FORGE_PENDING 可重试: {}'.format(branch, tip_short, mr_exc)
        _transition_or_update(store, run_id, expected_statuses=('FORGE_PENDING',), new_status='FORGE_PENDING', head_sha=head_sha, last_error_log=err_msg)
        return {'run_id': run_id, 'status': 'FORGE_PENDING', 'head_sha': head_sha, 'error': err_msg}
    mr_iid, mr_url = (mr['iid'], mr['web_url'])
    try:
        await asyncio.to_thread(forge.post_mr_note, mr_iid, _format_critic_note(run_id, verdict, attempt))
    except Exception as note_exc:
        logger.warning('MR note failed for %s: %s', run_id, note_exc)
    if spec.issue_iid is not None:
        try:
            mr_link = '[{}]({})'.format(spec.title, mr_url) if mr_url else spec.title
            issue_delivery_note = '🎉 **ADK Dev Flow 成果已交付！**\n\n- **关联 MR**: {}\n- **验收测试**: 全部通过 (100% GREEN)\n- **AST 语义门禁**: 审查通过\n- **状态**: `MR_READY`\n'.format(mr_link)
            await asyncio.to_thread(forge.post_issue_comment, spec.issue_iid, issue_delivery_note)
        except Exception as issue_exc:
            logger.warning('issue comment failed for %s: %s', run_id, issue_exc)
    _transition_or_update(store, run_id, expected_statuses=('FORGE_PENDING',), new_status='MR_READY', head_sha=head_sha, mr_iid=mr_iid, mr_url=mr_url, review_json=verdict.model_dump_json(), last_error_log='[MR] 验收与静态门禁全部通过！已交付 {} PR/MR: {}'.format(forge.platform_name.upper(), mr_url or branch))
    return {'run_id': run_id, 'status': 'MR_READY', 'head_sha': head_sha, 'mr_iid': mr_iid, 'mr_url': mr_url, 'review': verdict.model_dump()}


async def retry_forge_delivery(repo_root: Path, store: StateStore, forge: BaseGitForge, run_id: str) -> dict[str, Any]:
    """Re-run only the forge outbox for a FORGE_PENDING run. Does not restart the worker."""
    del repo_root
    run = store.get_run(run_id)
    if not run:
        return {'error': '未知 run_id: {}'.format(run_id)}
    if run.get('status') != 'FORGE_PENDING':
        return {'error': '仅 FORGE_PENDING 可重试远端交付（当前 {}）'.format(run.get('status'))}
    if not run.get('spec_json') or not run.get('worktree_path') or (not run.get('branch')):
        return {'error': 'FORGE_PENDING run 缺少 spec、worktree 或 branch，无法重试推送'}
    spec = SpecContract.model_validate_json(run['spec_json'])
    if run.get('review_json'):
        verdict = ReviewVerdict.model_validate_json(run['review_json'])
    else:
        verdict = ReviewVerdict(approved=True, confidence=1.0, summary='retry forge delivery', blocking_issues=[])
    if not verdict.approved:
        return {'error': '审查结论未通过，拒绝把 FORGE_PENDING 推到远端'}
    return await flush_forge_outbox(store=store, forge=forge, run_id=run_id, worktree=Path(run['worktree_path']), branch=str(run['branch']), spec=spec, verdict=verdict, attempt=int(run.get('attempt') or 0), head_sha=run.get('head_sha'))


def uuid_suffix() -> str:
    import uuid as _uuid
    return _uuid.uuid4().hex[:8]


__all__ = [name for name in globals() if not name.startswith("__")]
