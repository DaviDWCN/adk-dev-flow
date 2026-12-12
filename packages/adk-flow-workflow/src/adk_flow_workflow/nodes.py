from __future__ import annotations

from adk_flow_workflow.prelude import *  # noqa: F403

from adk_flow_workflow.engine import *  # noqa: F403

async def prepare_worktree_node(scope, node_input: Any) -> dict[str, Any]:
    text = node_input.parts[0].text if hasattr(node_input, 'parts') else str(node_input)
    payload = json.loads(text)
    spec = SpecContract.model_validate(payload['spec'])
    existing_run = scope.store.get_run(scope.run_id)
    assert existing_run is not None, 'run_id={} 不存在'.format(scope.run_id)
    branch = existing_run.get('branch') or getattr(spec, 'branch', None)
    if not branch:
        branch_pattern = os.environ.get('ADK_BRANCH_PATTERN')
        if branch_pattern:
            title_slug = re.sub('[^a-zA-Z0-9_-]+', '-', spec.title.lower()).strip('-')[:25]
            branch = branch_pattern.format(iid=spec.issue_iid or 'task', run_id=scope.run_id, run_id6=scope.run_id[:6], title=title_slug)
        else:
            branch = 'adk/issue-{}-{}'.format(spec.issue_iid or 'task', scope.run_id[:6])
    worktree = Path(existing_run['worktree_path']) if existing_run.get('worktree_path') else scope.repo_root / '.adk' / 'worktrees' / scope.run_id
    base_sha = existing_run.get('base_sha') or ''
    locked_test_sha256 = existing_run.get('locked_test_sha256') or ''
    locked_test_commit_sha = existing_run.get('locked_test_commit_sha') or ''
    is_valid_worktree = worktree.exists() and (worktree / '.git').exists()
    if not is_valid_worktree:
        if worktree.exists():
            try:
                shutil.rmtree(worktree, ignore_errors=True)
            except Exception:
                pass
            await _git(['worktree', 'prune'], scope.repo_root)
        worktree.parent.mkdir(parents=True, exist_ok=True)
        explicit_base = (getattr(spec, 'base_branch', None) or '').strip()
        base_ref = explicit_base or spec.target_branch
        res = await _git(['worktree', 'add', '-b', branch, str(worktree), base_ref], scope.repo_root)
        if res.returncode != 0:
            if explicit_base:
                probe_base = await _git(['rev-parse', '--verify', '--quiet', '{}^{{commit}}'.format(explicit_base)], scope.repo_root)
                if probe_base.returncode != 0:
                    raise RuntimeError('指定的基准分支 `{}` 不存在，拒绝静默回退到 HEAD: {}'.format(explicit_base, res.stderr.strip()))
            if worktree.exists():
                shutil.rmtree(worktree, ignore_errors=True)
                await _git(['worktree', 'prune'], scope.repo_root)
            branch_exists = await _git(['show-ref', '--verify', '--quiet', 'refs/heads/{}'.format(branch)], scope.repo_root)
            if branch_exists.returncode == 0:
                res = await _git(['worktree', 'add', str(worktree), branch], scope.repo_root)
            else:
                res = await _git(['worktree', 'add', '-b', branch, str(worktree), 'HEAD'], scope.repo_root)
                if res.returncode != 0:
                    if worktree.exists():
                        shutil.rmtree(worktree, ignore_errors=True)
                        await _git(['worktree', 'prune'], scope.repo_root)
                    res = await _git(['worktree', 'add', str(worktree), branch], scope.repo_root)
            if res.returncode != 0:
                raise RuntimeError('创建 Git Worktree 失败: {}'.format(res.stderr.strip()))
        base_res = await _git(['rev-parse', 'HEAD'], worktree)
        if base_res.returncode != 0:
            raise RuntimeError('读取基准 commit SHA 失败: {}'.format(base_res.stderr.strip()))
        base_sha = base_res.stdout.strip()
        test_file = worktree / spec.acceptance_test_path
        test_file.parent.mkdir(parents=True, exist_ok=True)
        test_file.write_text(spec.acceptance_test_code, encoding='utf-8')
        locked_test_sha256 = compute_file_sha256(test_file)
        add_res = await _git(['add', '--', spec.acceptance_test_path], worktree)
        if add_res.returncode != 0:
            raise RuntimeError('暂存验收测试失败: {}'.format(add_res.stderr.strip()))
        commit_res = await _git(['commit', '-m', 'test: lock acceptance test for {}'.format(spec.title)], worktree)
        if commit_res.returncode != 0:
            raise RuntimeError('提交锁定验收测试失败: {}'.format(commit_res.stderr.strip()))
        await save_and_commit_spec_in_worktree(spec, worktree=worktree, run_id=scope.run_id)
        lock_sha_res = await _git(['rev-parse', 'HEAD'], worktree)
        if lock_sha_res.returncode != 0:
            raise RuntimeError('读取锁定测试 commit SHA 失败: {}'.format(lock_sha_res.stderr.strip()))
        locked_test_commit_sha = lock_sha_res.stdout.strip()
        if spec.extra_dependencies:
            dep_ok, dep_msg = await rt().sync_worktree_dependencies(worktree, scope.repo_root, spec.extra_dependencies)
            if not dep_ok:
                raise RuntimeError('安装增量依赖失败: {}'.format(dep_msg))
        if spec.require_tdd_red and os.environ.get('ADK_SKIP_TDD_RED', '0') != '1':
            await run_tdd_red_preflight(spec, worktree=worktree, repo_root=scope.repo_root)
    else:
        await sanitize_worktree_state(worktree)
        if not base_sha:
            base_res = await _git(['rev-parse', 'HEAD'], worktree)
            base_sha = base_res.stdout.strip() if base_res.returncode == 0 else 'HEAD'
        if not locked_test_sha256:
            test_file = worktree / spec.acceptance_test_path
            if test_file.is_file():
                locked_test_sha256 = compute_file_sha256(test_file)
        if not locked_test_commit_sha:
            for commit_prefix in ('docs(spec): append OKF specification', 'test: lock acceptance test'):
                ltc_res = await _git(['log', '-n', '1', '--format=%H', '--fixed-strings', '--grep={}'.format(commit_prefix)], worktree)
                candidate = ltc_res.stdout.strip() if ltc_res.returncode == 0 else ''
                if candidate:
                    locked_test_commit_sha = candidate
                    break
    _transition_or_update(scope.store, scope.run_id, expected_statuses=('SPEC_LOCKED', 'ESCALATED', 'RUNNING'), new_status='RUNNING', branch=branch, worktree_path=str(worktree), base_sha=base_sha, locked_test_sha256=locked_test_sha256, locked_test_commit_sha=locked_test_commit_sha, attempt=0, last_error_sig='', last_error_log='[Architect] 📐 规约与测试用例已锁定，Worktree: {}'.format(worktree.name))
    return {'run_id': scope.run_id, 'spec': spec.model_dump(), 'branch': branch, 'worktree': str(worktree), 'base_sha': base_sha, 'locked_test_sha256': locked_test_sha256, 'locked_test_commit_sha': locked_test_commit_sha, 'attempt': 0, 'prev_error_sig': '', 'last_error_log': existing_run.get('last_error_log') or '' if scope.human_hint else '', 'human_hint': scope.human_hint or ''}


def _route(scope, node_input: dict[str, Any], route: str, reason: str | None=None) -> Event:
    """Structured record for every self-heal routing decision (issue #16)."""
    rt().flow_logging.emit('gate.decision', route=route, reason=reason, attempt=node_input.get('attempt'), err_sig=node_input.get('prev_error_sig'), escalation_reason=node_input.get('escalation_reason'))
    return Event(output=node_input, route=route)


async def execute_worker_node(scope, node_input: dict[str, Any]) -> dict[str, Any]:
    with rt().flow_logging.bind_run(node='execute_worker_node', attempt=int(node_input.get('attempt') or 0)):
        return await _execute_worker_node_impl(scope, node_input)


async def _execute_worker_node_impl(scope, node_input: dict[str, Any]) -> dict[str, Any]:
    spec = SpecContract.model_validate(node_input['spec'])
    worktree = Path(node_input['worktree'])
    attempt = int(node_input['attempt'])
    hint = str(node_input.get('human_hint') or '').strip()
    tasks_md = '\n'.join(('- [{}] {}: {} (允许文件: {})'.format(t.id, t.title, t.description, ', '.join(t.target_files)) for t in spec.tasks))
    if attempt == 0 and hint:
        _transition_or_update(scope.store, scope.run_id, expected_statuses=('RUNNING', 'REPAIRING'), new_status='REPAIRING', attempt=0, last_error_log='[Worker] 🔨 结合人工指令进入定向修复: {}'.format(hint[:60]))
        prev_err = str(node_input.get('last_error_log') or '')[-2000:]
        prompt = '用户已介入补充修复指令，请严格在白名单 `{}` 内修复代码，严禁修改锁定的验收测试 `{}`。\n\n用户补充指令:\n{}\n\nSpec 标题: {}\n任务清单:\n{}\n\n历史失败日志参考:\n```\n{}\n```'.format(spec.allowed_paths, spec.acceptance_test_path, hint, spec.title, tasks_md, prev_err)
        tb_slices = extract_traceback_code_slices(worktree, prev_err)
        if tb_slices:
            prompt += tb_slices
        node_input['human_hint'] = ''
    elif attempt == 0:
        _transition_or_update(scope.store, scope.run_id, expected_statuses=('RUNNING', 'ESCALATED'), new_status='RUNNING', attempt=0, last_error_log='[Worker] 🔨 工兵在隔离沙箱中施工: {}'.format(spec.title))
        prompt = '请严格依据以下冻结 Spec 实现功能，严禁修改锁定的验收测试文件 `{}`，且仅允许修改白名单路径 {}。\n\n标题: {}\n摘要: {}\n\n任务清单:\n{}\n\n完成后请确保代码检查与验收测试 `{}` 全部通过。'.format(spec.acceptance_test_path, spec.allowed_paths, spec.title, spec.summary, tasks_md, spec.acceptance_test_path)
    else:
        max_retries = get_max_repair_attempts()
        _transition_or_update(scope.store, scope.run_id, expected_statuses=('VERIFYING', 'REPAIRING', 'RUNNING', 'ESCALATED'), new_status='REPAIRING', attempt=attempt, last_error_log='[Worker] 🔨 正在执行第 {}/{} 轮修复'.format(attempt, max_retries))
        raw_err_log = str(node_input.get('last_error_log', ''))
        prompt = '第 {}/{} 轮定向修复。上次验收校验失败，请仅修复白名单 `{}` 内的业务代码使校验通过，严禁修改或删除验收测试 `{}`。\n\n失败日志:\n```\n{}\n```'.format(attempt, max_retries, spec.allowed_paths, spec.acceptance_test_path, raw_err_log[-3000:])
        tb_slices = extract_traceback_code_slices(worktree, raw_err_log)
        if tb_slices:
            prompt += tb_slices
        prev_summary = str(node_input.get('worker_summary') or '').strip()
        prev_changed = list(node_input.get('worker_changed_files') or [])
        if not prev_summary and (not prev_changed):
            recent_logs = scope.store.list_attempt_logs(scope.run_id, limit=2)
            if recent_logs:
                latest = recent_logs[0]
                prev_summary = str(latest.get('worker_summary') or '').strip()
                try:
                    prev_changed = list(json.loads(latest.get('changed_files') or '[]'))
                except Exception:
                    prev_changed = []
        if prev_summary or prev_changed:
            hint_lines = []
            if prev_summary:
                hint_lines.append('- 上一轮工兵自述: {}'.format(prev_summary[:500]))
            if prev_changed:
                hint_lines.append('- 上一轮实际改动文件: {}'.format(', '.join(prev_changed[:20])))
            else:
                hint_lines.append('- 上一轮实际改动文件: 无 (上一轮为空转) — 本轮必须真正写入/修改白名单内文件')
            prompt += '\n\n### 上一轮修复回执 (Repair Hint):\n' + '\n'.join(hint_lines) + '\n'
    if spec.design_doc:
        prompt += '\n\n### 架构设计方案 (Architecture Design):\n{}\n'.format(spec.design_doc.strip())
    ast_ctx = _build_ast_context(worktree, spec.allowed_paths)
    if ast_ctx:
        prompt += ast_ctx
    okf_rules = _load_okf_rules(worktree, scope.repo_root, allowed_paths=spec.allowed_paths)
    if okf_rules:
        prompt += okf_rules
    prompt += '\n\n### 完成回执格式（收尾必须输出）:\n完成后，在回复末尾输出一个 JSON 代码块作为结构化回执：\n```json\n{"changed_files": ["相对路径/改动文件.py"], "summary": "一句话完成摘要"}\n```'
    provider = rt().get_worker_provider()
    try:
        max_turns = int(os.environ.get('ADK_WORKER_MAX_TURNS', '15'))
    except ValueError:
        max_turns = 15
    worker_timeout: int | None = None
    if spec.spike:
        max_turns = max(60, max_turns * 4)
        try:
            base_timeout = int(os.environ.get('ADK_WORKER_TIMEOUT', '300'))
        except ValueError:
            base_timeout = 300
        worker_timeout = base_timeout * 2
    result = await provider.run_worker(worktree=worktree, prompt=prompt, run_id=scope.run_id, allowed_paths=spec.allowed_paths, locked_tests=[spec.acceptance_test_path], max_turns=max_turns, timeout_sec=worker_timeout)
    node_input['worker_summary'] = result.get('summary', '')
    node_input['worker_changed_files'] = list(result.get('changed_files') or [])
    return node_input


async def verify_python_node(scope, node_input: dict[str, Any]) -> Event:
    with rt().flow_logging.bind_run(node='verify_python_node', attempt=int(node_input.get('attempt') or 0)):
        return await _verify_python_node_impl(scope, node_input)


async def _verify_python_node_impl(scope, node_input: dict[str, Any]) -> Event:
    spec = SpecContract.model_validate(node_input['spec'])
    worktree = Path(node_input['worktree'])
    attempt = int(node_input['attempt'])
    _transition_or_update(scope.store, scope.run_id, expected_statuses=('RUNNING', 'REPAIRING', 'ESCALATED', 'VERIFYING'), new_status='VERIFYING', attempt=attempt, last_error_log='[Tester] 🧪 正在对工作区执行审计与 Pytest 验收门禁 (轮次: {})'.format(attempt))
    audit = await scope.pipeline.audit_worktree(worktree, allowed_paths=spec.allowed_paths, acceptance_test_path=spec.acceptance_test_path, locked_test_sha256=str(node_input.get('locked_test_sha256') or ''), locked_test_commit_sha=str(node_input.get('locked_test_commit_sha') or ''))
    failure_sections: list[str] = []
    zero_change = False
    lint_cmd: list[str] | None = None
    lint_res: CommandResult | None = None
    test_cmd: list[str] | None = None
    test_res: CommandResult | None = None
    if not audit.ok:
        failure_sections.append('[worktree_audit FAILED]\n' + '\n'.join(('- {}'.format(v) for v in audit.violations)))
    else:
        zero_change = False
        diff_base = str(node_input.get('locked_test_commit_sha') or node_input.get('base_sha') or '').strip()
        if diff_base:
            try:
                names_res = await _git(['diff', '--name-only', '{}..HEAD'.format(diff_base)], worktree)
                status_res = await _git(['status', '--porcelain', '-uall', '--ignored=matching'], worktree)
                committed_changed = [strip_dot_slash(line.strip()) for line in (names_res.stdout or '').splitlines() if line.strip() and (not _is_ephemeral_runtime_artifact(strip_dot_slash(line.strip())))]
                dirty_non_ephemeral = [strip_dot_slash(p) for p in _parse_porcelain_paths(status_res.stdout or '') if p.strip() and (not _is_ephemeral_runtime_artifact(strip_dot_slash(p)))]
                zero_change = names_res.returncode == 0 and (not committed_changed) and (not dirty_non_ephemeral) and (not list(audit.touched_files))
            except Exception:
                zero_change = False
        if zero_change:
            failure_sections.append('[zero_change VIOLATION]\n- 工兵本轮对隔离 worktree 零改动：基线以来无提交且无未提交变更，判定为空转违规')
        if spec.extra_dependencies:
            dep_ok, dep_msg = await rt().sync_worktree_dependencies(worktree, scope.repo_root, spec.extra_dependencies)
            if not dep_ok:
                failure_sections.append('[extra_dependencies sync_error]\n{}'.format(dep_msg))
        subproc_env = build_worktree_subproc_env(worktree, os.environ)
        lint_targets = [p for p in spec.allowed_paths if _is_ruff_lint_target(worktree, p)]
        paths_arg = ' '.join(('"{}"'.format(p) if any((c.isspace() for c in p)) else p for p in lint_targets)) if lint_targets else '.'
        lint_override = os.environ.get('ADK_LINT_CMD')
        if lint_targets or (lint_override is not None and lint_override.strip()):
            lint_args = ['check', *lint_targets] if lint_targets else ['check', '.']
            lint_cmd = rt().resolve_tool_command('ruff', lint_args, worktree=worktree, repo_root=scope.repo_root, env_override=lint_override, placeholder_vars={'paths': paths_arg})
        else:
            lint_cmd = None
        if lint_cmd is not None:
            try:
                lint_res = await rt().run_subprocess_safe(lint_cmd, cwd=worktree, env=subproc_env, timeout_sec=get_verify_timeout_sec())
                if lint_res.returncode != 0:
                    failure_sections.append('[lint cmd={} exit={}]\n{}\n{}'.format(' '.join(lint_cmd), lint_res.returncode, lint_res.stdout, lint_res.stderr))
            except OSError as exc:
                failure_sections.append('[lint cmd={} spawn_error]\n{}'.format(' '.join(lint_cmd), exc))
        test_override = os.environ.get('ADK_TEST_CMD')
        test_cmd = rt().resolve_tool_command('pytest', ['-q', spec.acceptance_test_path], worktree=worktree, repo_root=scope.repo_root, env_override=test_override, placeholder_vars={'test_path': spec.acceptance_test_path})
        explicit_skip = (test_override or '').strip().lower() in {'skip', 'none', 'off'}
        if not explicit_skip:
            test_cmd = _resolve_pytest_fallback(test_cmd, ['-q', spec.acceptance_test_path])
        if test_cmd is not None:
            try:
                test_res = await rt().run_subprocess_safe(test_cmd, cwd=worktree, env=subproc_env, timeout_sec=get_verify_timeout_sec())
                if test_res.returncode != 0:
                    failure_sections.append('[pytest cmd={} exit={}]\n{}\n{}'.format(' '.join(test_cmd), test_res.returncode, test_res.stdout, test_res.stderr))
            except OSError as exc:
                failure_sections.append('[pytest cmd={} spawn_error]\n{}'.format(' '.join(test_cmd), exc))
        tia_flag = os.environ.get('ADK_IMPACT_REGRESSION', '1').strip().lower()
        tia_enabled = tia_flag not in {'0', 'false', 'no', 'off', 'skip'}
        if not failure_sections and (not explicit_skip) and tia_enabled:
            impacted_tests = collect_impacted_regression_tests(spec, worktree)
            if impacted_tests:
                tia_args = ['-q', *impacted_tests]
                tia_cmd = rt().resolve_tool_command('pytest', tia_args, worktree=worktree, repo_root=scope.repo_root)
                tia_cmd = _resolve_pytest_fallback(tia_cmd, tia_args)
                if tia_cmd is not None:
                    try:
                        tia_res = await rt().run_subprocess_safe(tia_cmd, cwd=worktree, env=subproc_env, timeout_sec=get_verify_timeout_sec())
                        if tia_res.returncode != 0:
                            failure_sections.append('[impact_regression cmd={} exit={}]\n{}\n{}'.format(' '.join(tia_cmd), tia_res.returncode, tia_res.stdout, tia_res.stderr))
                    except OSError as exc:
                        failure_sections.append('[impact_regression cmd={} spawn_error]\n{}'.format(' '.join(tia_cmd), exc))
        regression_override = os.environ.get('ADK_REGRESSION_CMD')
        if not failure_sections and regression_override:
            wants_impacted = '{impacted_tests}' in regression_override
            reg_placeholder_vars: dict[str, str] = {'test_path': spec.acceptance_test_path}
            skip_regression = False
            if wants_impacted:
                prelock_payload = scope.store.get_prelock_data(scope.run_id)
                impacted_arg = build_impacted_tests_arg(worktree, prelock_payload.get('impact_analysis'), spec.acceptance_test_path, max_files=_regression_max_files())
                if impacted_arg:
                    reg_placeholder_vars['impacted_tests'] = impacted_arg
                else:
                    skip_regression = True
            reg_cmd = None
            if not skip_regression:
                reg_cmd = rt().resolve_tool_command('pytest', [] if wants_impacted else ['-q'], worktree=worktree, repo_root=scope.repo_root, env_override=regression_override, placeholder_vars=reg_placeholder_vars)
                if reg_cmd is not None:
                    reg_cmd = _resolve_pytest_fallback(reg_cmd, [] if wants_impacted else ['-q'])
            if reg_cmd is not None:
                try:
                    reg_res = await rt().run_subprocess_safe(reg_cmd, cwd=worktree, env=subproc_env, timeout_sec=get_verify_timeout_sec())
                    if reg_res.returncode != 0:
                        failure_sections.append('[regression cmd={} exit={}]\n{}\n{}'.format(' '.join(reg_cmd), reg_res.returncode, reg_res.stdout, reg_res.stderr))
                except OSError as exc:
                    failure_sections.append('[regression cmd={} spawn_error]\n{}'.format(' '.join(reg_cmd), exc))
    physical_changed = list(audit.touched_files) if audit.touched_files else list(node_input.get('worker_changed_files') or [])
    node_input['worker_changed_files'] = physical_changed
    post_green_enabled = os.environ.get('ADK_POST_GREEN_MUTATION', '').strip().lower() in ('1', 'true', 'yes')
    if not failure_sections and post_green_enabled and spec.require_tdd_red and spec.require_mutation_gate:
        from adk_flow_sandbox.guard import is_path_under as _guard_under
        norm_test_rel = strip_dot_slash(spec.acceptance_test_path)
        mut_candidates = [f for f in physical_changed if f.endswith('.py') and f != norm_test_rel and any((_guard_under(f, allowed) for allowed in spec.allowed_paths))]
        if not mut_candidates:
            mut_candidates = [tf for t in spec.tasks for tf in t.target_files if tf.endswith('.py') and (worktree / tf).is_file()]
        seen_mut: set[str] = set()
        target_sources: list[tuple[str, str]] = []
        for tf in mut_candidates:
            if tf in seen_mut:
                continue
            seen_mut.add(tf)
            fp = worktree / tf
            if fp.is_file():
                target_sources.append((tf, fp.read_text(encoding='utf-8', errors='replace')))
        wt_test_file = worktree / norm_test_rel
        test_src_code = wt_test_file.read_text(encoding='utf-8', errors='replace') if wt_test_file.is_file() else spec.acceptance_test_code
        if target_sources:
            extra_py = [str(worktree / 'src'), str(worktree)]
            total_mutants = 0
            total_killed = 0
            all_survived: list[str] = []
            all_acceptable = True
            for target_rel, target_code in target_sources:
                mut_target_lines: set[int] | None = None
                diff_base_mut = str(node_input.get('locked_test_commit_sha') or node_input.get('base_sha') or '').strip()
                if diff_base_mut:
                    try:
                        diff_res = await _git(['diff', '-U0', diff_base_mut, '--', target_rel], worktree)
                        if diff_res.returncode == 0 and (diff_res.stdout or '').strip():
                            mut_target_lines = parse_changed_lines_from_unified_diff(diff_res.stdout)
                    except Exception:
                        mut_target_lines = None
                m_report = await evaluate_test_against_mutants(target_source=target_code, test_source=test_src_code, target_module_name=target_rel, min_kill_ratio=0.85, max_mutants=30, extra_pythonpaths=extra_py, target_lines=mut_target_lines)
                total_mutants += m_report.total_mutants
                total_killed += m_report.killed_count
                all_survived.extend(('{}: {}'.format(target_rel, d) for d in m_report.survived_details))
                if not m_report.is_acceptable:
                    all_acceptable = False
            combined_ratio = total_killed / total_mutants if total_mutants > 0 else 1.0
            if not (all_acceptable and combined_ratio >= 0.85):
                failure_sections.append("[post_green_mutation FAILED] 变异测试击杀率未达 85.0% ({:.1%})。\n".format(combined_ratio) + '\n'.join(all_survived[:10]))
    if not failure_sections:
        summary_line = ''
        if test_res is not None and test_res.stdout.strip():
            lines = [line.strip() for line in test_res.stdout.strip().splitlines() if line.strip()]
            summary_line = lines[-1] if lines else 'Passed'
        else:
            summary_line = 'Passed'
        scope.verification['record'] = {'test_cmd': ' '.join(test_cmd) if test_cmd else 'pytest -q {}'.format(spec.acceptance_test_path), 'test_exit': test_res.returncode if test_res is not None else 0, 'test_summary': summary_line, 'lint_cmd': ' '.join(lint_cmd) if lint_cmd else '', 'lint_exit': lint_res.returncode if lint_cmd and lint_res is not None else 0, 'audit_passed': audit.ok}
        scope.store.log_attempt(scope.run_id, attempt, worker_summary=str(node_input.get('worker_summary') or ''), changed_files=physical_changed)
        scope.store.update_run(scope.run_id, last_error_log='[Verification] ✅ 物理跑测全绿，正在执行 AST 静态门禁与交付入库')
        rt().flow_logging.emit('verify.round', outcome='passed', audit_ok=audit.ok, zero_change=False, test_exit=test_res.returncode if test_res is not None else 0, lint_exit=lint_res.returncode if lint_cmd and lint_res is not None else 0, test_summary=summary_line)
        return _route(scope, node_input, 'passed')
    combined_err = '\n\n'.join(failure_sections)
    err_sig = compute_error_signature(combined_err, worktree=worktree)
    next_attempt = attempt + 1
    repeated_same_error = bool(node_input.get('prev_error_sig')) and err_sig == node_input['prev_error_sig']
    node_input['attempt'] = next_attempt
    node_input['prev_error_sig'] = err_sig
    node_input['last_error_log'] = combined_err
    scope.store.log_attempt(scope.run_id, attempt, err_sig=err_sig, combined_err=combined_err[-4000:], worker_summary=str(node_input.get('worker_summary') or ''), changed_files=physical_changed)
    scope.store.update_run(scope.run_id, attempt=next_attempt, last_error_sig=err_sig, last_error_log=combined_err[-4000:])
    rt().flow_logging.emit('verify.round', outcome='failed', audit_ok=audit.ok, audit_violation_count=len(audit.violations), zero_change=zero_change, test_exit=test_res.returncode if test_res is not None else None, lint_exit=lint_res.returncode if lint_cmd and lint_res is not None else None, err_sig=err_sig, prev_error_sig=node_input.get('prev_error_sig'), next_attempt=next_attempt, repeated_same_error=repeated_same_error, sections=[section.split(']', 1)[0].lstrip('[') for section in failure_sections], combined_err_artifact=rt().flow_logging.write_artifact('verify-a{}-combined_err.txt'.format(attempt), combined_err) or None)
    if zero_change:
        node_input['escalation_reason'] = '工兵本轮零改动（未产生任何代码变更），立即熔断避免空转烧轮次'
        _transition_or_update(scope.store, scope.run_id, expected_statuses=('VERIFYING',), new_status='ESCALATED')
        return _route(scope, node_input, 'escalated', reason='zero_change')
    max_retries = get_max_repair_attempts()
    gate_labels: list[str] = []
    for section in failure_sections:
        head = section.split(']', 1)[0]
        if head.startswith('['):
            gate_labels.append(head[1:].split()[0])
    gate_suffix = ' ' + ' '.join(dict.fromkeys(gate_labels)) if gate_labels else ''
    if next_attempt > max_retries or repeated_same_error:
        node_input['escalation_reason'] = '连续两轮出现相同的报错指纹，触发防死循环熔断{}'.format(gate_suffix) if repeated_same_error else '已达最大自动修复轮次上限 ({}){}'.format(max_retries, gate_suffix)
        _transition_or_update(scope.store, scope.run_id, expected_statuses=('VERIFYING',), new_status='ESCALATED')
        return _route(scope, node_input, 'escalated', reason='repeated_same_error' if repeated_same_error else 'max_retries')
    _transition_or_update(scope.store, scope.run_id, expected_statuses=('VERIFYING',), new_status='REPAIRING')
    return _route(scope, node_input, 'retry')


async def publish_mr_node(scope, node_input: Any) -> dict[str, Any]:
    run = scope.store.get_run(scope.run_id)
    if run is None:
        raise RuntimeError('run_id={} 在发布阶段未找到'.format(scope.run_id))
    spec = SpecContract.model_validate_json(run['spec_json'])
    worktree = Path(run['worktree_path'])
    branch = run['branch']
    attempt = int(run.get('attempt') or 0)
    base_sha = str(run.get('base_sha') or 'HEAD~1')
    diff_base = str(run.get('locked_test_commit_sha') or base_sha)
    status_res = await _git(['status', '--porcelain', '-uall'], worktree)
    paths_to_stage: list[str] = []
    if status_res.returncode == 0 and status_res.stdout.strip():
        raw_paths = _parse_porcelain_paths(status_res.stdout)
        seen_stage: set[str] = set()
        for raw_p in raw_paths:
            norm_p = strip_dot_slash(raw_p)
            if not norm_p or _is_ephemeral_runtime_artifact(norm_p):
                continue
            if norm_p not in seen_stage:
                seen_stage.add(norm_p)
                paths_to_stage.append(norm_p)
    if paths_to_stage:
        add_res = await _git(['add', '-A', '--', *paths_to_stage], worktree)
        if add_res.returncode != 0:
            err_msg = '沙箱改动 git add 失败，拒绝发布空提交: {}'.format(add_res.stderr.strip())
            _transition_or_update(scope.store, scope.run_id, expected_statuses=('VERIFYING', 'REVIEWING', 'RUNNING'), new_status='ESCALATED', last_error_log=err_msg)
            return {'run_id': scope.run_id, 'status': 'ESCALATED', 'error': err_msg}
        staged_res = await _git(['diff', '--cached', '--quiet'], worktree)
        if staged_res.returncode != 0:
            commit_res = await _git(['commit', '-m', 'feat: {}'.format(spec.title)], worktree)
            if commit_res.returncode != 0 and 'nothing to commit' not in (commit_res.stdout + commit_res.stderr).lower():
                detail = (commit_res.stderr or commit_res.stdout).strip()
                err_msg = '沙箱改动 git commit 失败，拒绝发布空提交: {}'.format(detail)
                _transition_or_update(scope.store, scope.run_id, expected_statuses=('VERIFYING', 'REVIEWING', 'RUNNING'), new_status='ESCALATED', last_error_log=err_msg)
                return {'run_id': scope.run_id, 'status': 'ESCALATED', 'error': err_msg}
    _transition_or_update(scope.store, scope.run_id, expected_statuses=('VERIFYING', 'REVIEWING'), new_status='REVIEWING', last_error_log='[Gate] 正在执行 AST/DFG 硬门禁，并请求只读 Diff Critic（Critic 不能推翻 AST 否决）')
    ast_findings = list(scope.verification.get('ast_findings') or [])
    if not ast_findings and worktree.exists():
        try:
            names_res = await _git(['diff', '--name-only', '{}..HEAD'.format(diff_base)], worktree)
            changed_files = [line.strip() for line in names_res.stdout.splitlines() if line.strip()] if names_res.returncode == 0 else []
            definitions_by_file: dict[str, list[str]] = {}
            for f in changed_files:
                if not f.endswith('.py'):
                    continue
                base_code = ''
                base_res = await _git(['show', '{}:{}'.format(diff_base, f)], worktree)
                if base_res.returncode == 0:
                    base_code = base_res.stdout
                new_p = worktree / f
                new_code = new_p.read_text(encoding='utf-8', errors='replace') if new_p.exists() else ''
                if new_code.strip():
                    try:
                        tree = ast.parse(new_code, filename=f)
                        vis = rt().SymbolVisitor(new_code.splitlines())
                        vis.visit(tree)
                        definitions_by_file[f] = [k for k, v in vis.definitions.items() if not v.is_local]
                    except Exception:
                        pass
                report = rt().audit_ast_diff(base_code, new_code, file_path=f)
                if report.has_issues:
                    ast_findings.append(report.to_dict())
            missing_symbols = audit_symbol_alignment(spec.tasks, definitions_by_file)
            if missing_symbols:
                ast_findings.append({'file_path': 'spec.tasks', 'breaking_issues': missing_symbols, 'syntax_ok': True, 'has_issues': True})
            if any((f.endswith(('.py', '.md')) for f in changed_files)):
                from adk_flow_graph.ast_graph import CodeGraph
                from adk_flow_okf.okf import validate_repo
                with CodeGraph(worktree) as doc_cg:
                    doc_cg.sync_working_tree()
                    doc_report = validate_repo(worktree, check_code=True, code_graph=doc_cg)
                doc_errors = ['{}: {}'.format(err['path'], err['message']) for err in doc_report.get('errors', [])]
                if doc_errors:
                    ast_findings.append({'file_path': 'docs/code-doc-consistency', 'breaking_issues': doc_errors, 'syntax_ok': True, 'has_issues': True})
            scope.verification['ast_findings'] = ast_findings
        except Exception as exc:
            err_msg = '[AST 审计器内部错误，fail-closed 拦截发布] {}: {}'.format(type(exc).__name__, exc)
            _escalate_run(scope.store, scope.run_id, last_error_log=err_msg)
            return {'run_id': scope.run_id, 'status': 'ESCALATED', 'error': err_msg}
    if isinstance(node_input, dict):
        injected = node_input.get('ast_findings') or node_input.get('ast_static_audit') or (node_input.get('review', {}).get('ast_findings') if isinstance(node_input.get('review'), dict) else None)
        if injected:
            ast_findings.extend(injected)
    blocking_issues: list[str] = []
    for finding in ast_findings:
        if finding.get('has_issues'):
            blocking_issues.extend(finding.get('breaking_issues', []))
            blocking_issues.extend(finding.get('dangerous_nodes', []))
            if finding.get('syntax_error'):
                blocking_issues.append(str(finding['syntax_error']))
    raw_dict = parse_review_verdict_dict(node_input) if isinstance(node_input, (str, dict)) and (not isinstance(node_input, dict)) or (isinstance(node_input, dict) and 'approved' in node_input) else None
    if raw_dict is not None:
        critic_dict: dict[str, Any] | None = raw_dict
    elif _delivery_critic_enabled():
        critic_dict = await rt().run_readonly_critic_review(spec=spec, worktree=worktree, base_sha=diff_base, ast_findings=ast_findings, run_id=scope.run_id)
    else:
        critic_dict = None
    verdict = _verdict_from_delivery(critic_dict, ast_findings, blocking_issues)
    mr_url = ''
    mr_iid = None
    try:
        await save_and_commit_spec_in_worktree(spec, worktree=worktree, run_id=scope.run_id)
    except Exception as exc:
        logger.warning('spec commit skipped for %s: %s', scope.run_id, exc)
    audit_file_rel = '.adk/audit/review_{}.md'.format(scope.run_id)
    audit_file = worktree / '.adk' / 'audit' / 'review_{}.md'.format(scope.run_id)
    audit_file.parent.mkdir(parents=True, exist_ok=True)
    provenance = {'base_sha': run.get('base_sha') or '', 'locked_test_commit_sha': run.get('locked_test_commit_sha') or '', 'attempt': attempt, 'generator': 'adk-dev-flow:delivery'}
    audit_content = verdict.to_okf_markdown(run_id=scope.run_id, provenance=provenance, raw_report=_format_critic_note(scope.run_id, verdict, attempt))
    try:
        audit_file.write_text(audit_content, encoding='utf-8')
    except Exception as exc:
        err_msg = '写入 Step 8 审计文件失败 ({}): {}'.format(audit_file_rel, exc)
        _escalate_run(scope.store, scope.run_id, last_error_log=err_msg)
        return {'run_id': scope.run_id, 'status': 'ESCALATED', 'error': err_msg}
    head_probe = await _git(['rev-parse', '--verify', '--quiet', 'HEAD'], worktree)
    if head_probe.returncode == 0:
        add_res = await _git(['add', '-f', '--', audit_file_rel], worktree)
        if add_res.returncode != 0:
            err_msg = 'git add Step 8 审计文件失败 ({}): {}'.format(audit_file_rel, add_res.stderr.strip())
            _escalate_run(scope.store, scope.run_id, last_error_log=err_msg)
            return {'run_id': scope.run_id, 'status': 'ESCALATED', 'error': err_msg}
        commit_res = await _git(['commit', '-m', 'docs(audit): append OKF delivery record for {}'.format(scope.run_id)], worktree)
        if commit_res.returncode != 0 and 'nothing to commit' not in (commit_res.stdout + commit_res.stderr).lower():
            err_msg = '提交 Step 8 审计文件失败 ({}): {}'.format(audit_file_rel, commit_res.stderr.strip())
            _escalate_run(scope.store, scope.run_id, last_error_log=err_msg)
            return {'run_id': scope.run_id, 'status': 'ESCALATED', 'error': err_msg}
    if not verdict.approved:
        veto_reason = '[交付门禁否决] {}'.format(verdict.summary)
        if verdict.blocking_issues:
            veto_reason += ' | 阻断问题: {}'.format('; '.join(verdict.blocking_issues[:3]))
        _transition_or_update(scope.store, scope.run_id, expected_statuses=('REVIEWING', 'VERIFYING'), new_status='ESCALATED', mr_iid=mr_iid, mr_url=mr_url, review_json=verdict.model_dump_json(), last_error_log=veto_reason)
        return {'run_id': scope.run_id, 'status': 'ESCALATED', 'mr_iid': mr_iid, 'mr_url': mr_url, 'review': verdict.model_dump(), 'error': veto_reason}
    try:
        resolved_err = ''
        resolved_sig = ''
        for log_entry in scope.store.list_attempt_logs(scope.run_id, limit=10):
            if (log_entry.get('combined_err') or '').strip():
                resolved_err = str(log_entry['combined_err'])
                resolved_sig = str(log_entry.get('err_sig') or '').strip()
                break
        if not resolved_err:
            raw_last = str(run.get('last_error_log') or '')
            if not raw_last.startswith('[Verification] ✅'):
                resolved_err = raw_last
                resolved_sig = str(run.get('last_error_sig') or '').strip()
        fix_diff_stat = ''
        if worktree.exists() and diff_base:
            stat_res = await _git(['diff', '--stat', '{}..HEAD'.format(diff_base)], worktree)
            if stat_res.returncode == 0:
                fix_diff_stat = (stat_res.stdout or '').strip()
        await save_distilled_knowledge(spec=spec, worktree=worktree, run_id=scope.run_id, verdict=verdict, attempt=attempt, last_error_log=resolved_err, error_sig=resolved_sig, fix_diff_stat=fix_diff_stat)
    except Exception as exc:
        logger.warning('learned-rule proposal skipped for %s: %s', scope.run_id, exc)
    head_sha: str | None = None
    head_res = await _git(['rev-parse', 'HEAD'], worktree)
    if head_res.returncode == 0:
        head_sha = head_res.stdout.strip() or None
    _transition_or_update(scope.store, scope.run_id, expected_statuses=('REVIEWING', 'VERIFYING'), new_status='FORGE_PENDING', head_sha=head_sha, review_json=verdict.model_dump_json(), last_error_log='[Forge] 本地审计已提交，等待幂等推送 PR/MR。')
    return await flush_forge_outbox(store=scope.store, forge=scope.forge, run_id=scope.run_id, worktree=worktree, branch=branch, spec=spec, verdict=verdict, attempt=attempt, head_sha=head_sha, verification=scope.verification.get('record'))


async def escalate_node(scope, node_input: dict[str, Any]) -> dict[str, Any]:
    reason = node_input.get('escalation_reason', '验证失败')
    err_log = str(node_input.get('last_error_log', ''))
    tags: list[str] = []
    for line in err_log.splitlines():
        stripped = line.strip()
        if stripped.startswith('['):
            tags.append(stripped[:240])
    tag_head = '\n'.join(dict.fromkeys(tags[:6]))
    tail = err_log[-1000:]
    preserved = '{}\n{}'.format(tag_head, tail) if tag_head and tag_head not in tail else tail
    _transition_or_update(scope.store, scope.run_id, expected_statuses=('VERIFYING', 'REVIEWING', 'RUNNING', 'REPAIRING', 'SPEC_LOCKED', 'FORGE_PENDING', 'ESCALATED'), new_status='ESCALATED', last_error_log='[Alert] 🚨 流水线熔断: {}\n{}'.format(reason, preserved))
    return {'run_id': scope.run_id, 'status': 'ESCALATED', 'reason': reason, 'worktree': node_input['worktree'], 'last_error_log': str(node_input.get('last_error_log', ''))[-2000:]}


async def prelock_impact_node(scope, node_input: Any) -> dict[str, Any]:
    text = node_input.parts[0].text if hasattr(node_input, 'parts') else str(node_input)
    payload = json.loads(text)
    spec = SpecContract.model_validate(payload['spec'])
    requirement = str(payload.get('requirement') or spec.summary)
    target_paths = list(spec.allowed_paths)
    pipeline = DevPipeline(scope.repo_root, store=scope.store)
    try:
        report = pipeline.analyze(target_paths, sync_working_tree=True)
        impact_dict = report.to_dict()
    finally:
        pipeline.close()
    scope.store.merge_prelock_data(scope.run_id, impact_analysis=impact_dict, design_doc=spec.design_doc)
    _transition_or_update(scope.store, scope.run_id, expected_statuses=('SPEC_DRAFTING', 'SPEC_DESIGNED', 'TEST_GENERATED', 'PRE_CRITIC_REVIEWED'), new_status='SPEC_DESIGNED', last_error_log='[Architect] 📐 AST 影响面分析完成 ({} 关联文件)'.format(len(impact_dict.get('impacted_production_files', []))))
    return {'run_id': scope.run_id, 'spec': spec.model_dump(), 'requirement': requirement, 'impact_analysis': impact_dict}


async def prelock_preflight_node(scope, node_input: dict[str, Any]) -> Event:
    spec = SpecContract.model_validate(node_input['spec'])
    red_evidence: dict[str, Any]
    if spec.require_tdd_red and os.environ.get('ADK_SKIP_TDD_RED', '0') != '1':
        red_res = await asyncio.to_thread(run_isolated_tdd_red_preflight, scope.repo_root, spec.acceptance_test_path, spec.acceptance_test_code, extra_dependencies=spec.extra_dependencies)
        if not red_res.get('ok'):
            err_msg = str(red_res.get('error') or 'TDD 红灯预检失败')
            node_input['error'] = err_msg
            node_input['red_evidence'] = red_res
            scope.store.merge_prelock_data(scope.run_id, red_evidence=red_res, prelock_error=err_msg)
            scope.store.update_run(scope.run_id, last_error_log='[Tester] ❌ {}'.format(err_msg[-1500:]))
            return Event(output=node_input, route='failed')
        red_evidence = red_res
    else:
        red_evidence = {'ok': True, 'test_path': spec.acceptance_test_path, 'test_sha256': compute_sha256_bytes(spec.acceptance_test_code.encode('utf-8')), 'exit_code': 0, 'is_pure_semantic_failure': False, 'skipped_red': True}
    scope.store.clear_prelock_keys(scope.run_id, 'pre_critic_report', 'prelock_error')
    scope.store.merge_prelock_data(scope.run_id, red_evidence=red_evidence)
    _transition_or_update(scope.store, scope.run_id, expected_statuses=('SPEC_DRAFTING', 'SPEC_DESIGNED', 'TEST_GENERATED', 'PRE_CRITIC_REVIEWED'), new_status='TEST_GENERATED', last_error_log='[Tester] 🧪 基线红灯预检通过（已绑定测试 SHA-256 证据）')
    node_input['red_evidence'] = red_evidence
    return Event(output=node_input, route='passed')


async def prelock_critic_node(scope, node_input: dict[str, Any]) -> dict[str, Any]:
    spec = SpecContract.model_validate(node_input['spec'])
    pre_critic = await run_pre_critic_review(spec, run_id=scope.run_id, requirement=str(node_input.get('requirement') or spec.summary), impact_analysis=node_input.get('impact_analysis'), red_evidence=node_input.get('red_evidence'))
    scope.store.merge_prelock_data(scope.run_id, pre_critic_report=pre_critic)
    if pre_critic.get('approved'):
        scope.store.clear_prelock_keys(scope.run_id, 'prelock_error')
        _transition_or_update(scope.store, scope.run_id, expected_statuses=('SPEC_DESIGNED', 'TEST_GENERATED', 'PRE_CRITIC_REVIEWED'), new_status='PRE_CRITIC_REVIEWED', last_error_log='[Critic] 🧐 Step 3 前置双审通过: {}'.format(pre_critic.get('summary', '')[:200]))
        return {'run_id': scope.run_id, 'status': 'PRE_CRITIC_REVIEWED', 'pre_critic_report': pre_critic}
    issues_str = '; '.join(pre_critic.get('blocking_issues') or [pre_critic.get('summary', '')])
    scope.store.merge_prelock_data(scope.run_id, prelock_error='Step 3 Pre-Critic 未通过: {}'.format(issues_str))
    run_now = scope.store.get_run(scope.run_id)
    if run_now and run_now.get('status') == 'PRE_CRITIC_REVIEWED':
        _transition_or_update(scope.store, scope.run_id, expected_statuses=('PRE_CRITIC_REVIEWED',), new_status='TEST_GENERATED')
    scope.store.update_run(scope.run_id, last_error_log='[Critic] ⚠️ Step 3 前置双审未通过: {}'.format(issues_str[:1000]))
    return {'run_id': scope.run_id, 'status': 'TEST_GENERATED', 'pre_critic_report': pre_critic, 'error': issues_str}


async def prelock_failed_node(scope, node_input: dict[str, Any]) -> dict[str, Any]:
    err_msg = str(node_input.get('error') or 'Pre-Lock 预检失败')
    scope.store.merge_prelock_data(scope.run_id, prelock_error=err_msg)
    run_now = scope.store.get_run(scope.run_id)
    return {'run_id': scope.run_id, 'status': (run_now or {}).get('status', 'SPEC_DESIGNED'), 'error': err_msg}
