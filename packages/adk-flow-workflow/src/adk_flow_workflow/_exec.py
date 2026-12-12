from __future__ import annotations

from adk_flow_workflow.prelude import *  # noqa: F403
from adk_flow_workflow.engine import *  # noqa: F403

async def execute_workflow_run(repo_root: Path, store: StateStore, gl: BaseGitForge, run_id: str, human_hint: str | None=None) -> dict[str, Any]:
    run = store.get_run(run_id)
    if not run or not run.get('spec_json'):
        raise ValueError('run_id={} 未找到或尚未锁定 Spec'.format(run_id))
    workflow = rt().build_dev_workflow(repo_root, store, gl, run_id=run_id, human_hint=human_hint)
    session_service = InMemorySessionService()
    session_id = '{}-{}-{}'.format(run_id, int(run.get('attempt') or 0), bool(human_hint))
    await session_service.create_session(app_name='adk_dev_flow', user_id='developer', session_id=session_id)
    with rt().flow_logging.bind_run(repo_root=repo_root, run_id=run_id, phase='dev'):
        rt().flow_logging.emit('run.start', session_id=session_id, attempt=int(run.get('attempt') or 0), human_hint=bool(human_hint), config=_config_snapshot())
        runner = rt().make_adk_runner(workflow, session_service)
        payload = json.dumps({'run_id': run_id, 'spec': json.loads(run['spec_json'])}, ensure_ascii=False)
        msg = types.Content(role='user', parts=[types.Part(text=payload)])
        try:
            async for _ in runner.run_async(user_id='developer', session_id=session_id, new_message=msg):
                pass
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            rt().flow_logging.emit('run.crash', level=logging.ERROR, exc_info=exc, repr=repr(exc)[:500])
            _escalate_run(store, run_id, last_error_log='Workflow 异常: {!r}'.format(exc))
    final = store.get_run(run_id) or {}
    return {'run_id': run_id, 'status': final.get('status'), 'mr_url': final.get('mr_url'), 'head_sha': final.get('head_sha')}


async def execute_prelock_workflow(repo_root: Path, store: StateStore, run_id: str, spec: SpecContract, requirement: str='') -> dict[str, Any]:
    """Execute the deterministic Pre-Lock Steps 1-3 via Google ADK Workflow and halt at Step 4 HITL."""
    run = store.get_run(run_id)
    if not run:
        return {'error': '未知 run_id: {}'.format(run_id)}
    store.clear_prelock_keys(run_id, 'prelock_error')
    wf = rt().build_prelock_workflow(repo_root, store, run_id=run_id)
    session_service = InMemorySessionService()
    session_id = 'prelock-{}-{}'.format(run_id, uuid_suffix())
    await session_service.create_session(app_name='adk_dev_flow', user_id='developer', session_id=session_id)
    with rt().flow_logging.bind_run(repo_root=repo_root, run_id=run_id, phase='prelock'):
        rt().flow_logging.emit('run.start', session_id=session_id, attempt=0, human_hint=False, config=_config_snapshot())
        runner = rt().make_adk_runner(wf, session_service)
        payload = json.dumps({'run_id': run_id, 'spec': spec.model_dump(), 'requirement': requirement or spec.summary}, ensure_ascii=False)
        msg = types.Content(role='user', parts=[types.Part(text=payload)])
        async for _ in runner.run_async(user_id='developer', session_id=session_id, new_message=msg):
            pass
    final_run = store.get_run(run_id) or {}
    prelock = store.get_prelock_data(run_id)
    result: dict[str, Any] = {'run_id': run_id, 'status': final_run.get('status'), 'impact_analysis': prelock.get('impact_analysis'), 'red_evidence': prelock.get('red_evidence'), 'pre_critic_report': prelock.get('pre_critic_report')}
    if prelock.get('prelock_error'):
        result['error'] = prelock['prelock_error']
    return result
