from __future__ import annotations

import ast
import inspect
import signal
import subprocess
import sys
import threading
import typing
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest


def test_get_type_hints_and_runtime_behavior_for_audit_functions():
    from adk_dev_flow.models import AtomicTask
    from adk_dev_flow.workflow import audit_symbol_alignment
    from adk_flow_graph.ast_graph import audit_ast_diff

    hints_diff = typing.get_type_hints(audit_ast_diff)
    assert "allowed_dangerous_calls" in hints_diff
    assert Sequence in typing.get_args(hints_diff["allowed_dangerous_calls"])

    hints_align = typing.get_type_hints(audit_symbol_alignment)
    assert hints_align["tasks"] == list[AtomicTask]

    tasks = [
        AtomicTask(
            id="T1",
            title="t",
            description="d",
            target_files=["src/a.py"],
            target_symbols=["present_fn"],
        )
    ]
    assert audit_symbol_alignment(tasks, {"src/a.py": ["present_fn"]}) == []
    missing = audit_symbol_alignment(tasks, {"src/a.py": ["other_fn"]})
    assert len(missing) == 1 and "present_fn" in missing[0]


def test_flow_log_adapters_lazy_export_preserves_stub_isolation():
    code = (
        "import sys\n"
        "import adk_dev_flow.flow_log_adapters as a\n"
        "assert 'google.adk.plugins' not in sys.modules\n"
        "assert 'FlowLogPlugin' in a.__all__\n"
        "assert 'FlowLogPlugin' not in vars(a)\n"
        "try:\n"
        "    getattr(a, 'NonExistentAdapterSymbol')\n"
        "except AttributeError:\n"
        "    pass\n"
        "else:\n"
        "    raise AssertionError('Expected AttributeError')\n"
        "assert 'google.adk.plugins' not in sys.modules\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, f"Stub isolation check failed:\n{proc.stdout}\n{proc.stderr}"

    from google.adk.plugins.base_plugin import BasePlugin
    import adk_dev_flow.flow_log_adapters as adapters

    cls = getattr(adapters, "FlowLogPlugin")
    assert inspect.isclass(cls)
    assert issubclass(cls, BasePlugin)
    assert cls is adapters._get_plugin_cls()


def test_ruff_f821_f822_async221_f841_clean_on_targets():
    root = Path(__file__).resolve().parents[1]
    targets = [
        str(root / "packages" / "adk-flow-graph" / "src" / "adk_flow_graph" / "ast_graph.py"),
        str(root / "src" / "adk_dev_flow" / "workflow.py"),
        str(root / "src" / "adk_dev_flow" / "flow_log_adapters.py"),
        str(root / "packages" / "adk-flow-sandbox" / "src" / "adk_flow_sandbox" / "subproc.py"),
    ]
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--isolated",
            "--select",
            "F821,F822,ASYNC221,F841",
            *targets,
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"ruff failed:\n{proc.stdout}\n{proc.stderr}"


def test_build_dev_workflow_removes_deliver_mr_node_and_preserves_routing(tmp_path: Path):
    from adk_dev_flow.forge_client import NullGitForge
    from adk_dev_flow.state_store import StateStore
    from adk_dev_flow.workflow import build_dev_workflow

    wf_path = Path(__file__).resolve().parents[1] / "src" / "adk_dev_flow" / "workflow.py"
    tree = ast.parse(wf_path.read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "build_dev_workflow")
    names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
    assert "deliver_mr_node" not in names

    wf = build_dev_workflow(tmp_path, StateStore(tmp_path), NullGitForge(), "dummy-run")
    assert len(wf.edges) == 2
    routing = wf.edges[1][1]
    assert isinstance(routing, dict)
    assert routing["passed"].__name__ == "publish_mr_node"
    assert routing["retry"].__name__ == "execute_worker_node"
    assert routing["escalated"].__name__ == "escalate_node"


@pytest.mark.asyncio
async def test_terminate_process_tree_offloads_taskkill_and_preserves_posix_branch():
    import adk_flow_sandbox.subproc as subproc_mod

    src_path = (
        Path(__file__).resolve().parents[1]
        / "packages"
        / "adk-flow-sandbox"
        / "src"
        / "adk_flow_sandbox"
        / "subproc.py"
    )
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    fn = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "_terminate_process_tree"
    )
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in ("run", "check_output", "call", "check_call"):
                pytest.fail(f"_terminate_process_tree must not call subprocess.{node.func.attr} directly")

    event_loop_thread_id = threading.get_ident()
    observed_threads: list[int] = []

    def fake_sp_run(*args, **kwargs):
        observed_threads.append(threading.get_ident())
        return SimpleNamespace(returncode=0)

    # Case 1: win32 with job_handle -> taskkill runs off event-loop thread + TerminateJobObject + CloseHandle + kill + wait
    fake_proc = SimpleNamespace(pid=99999, returncode=None)
    fake_proc.kill = mock.Mock()
    fake_proc.wait = mock.AsyncMock(return_value=0)

    with (
        mock.patch.object(subproc_mod.sys, "platform", "win32"),
        mock.patch.object(subproc_mod, "ctypes", create=True) as mock_ctypes,
        mock.patch("subprocess.run", side_effect=fake_sp_run) as mock_sp_run,
    ):
        mock_ctypes.windll.kernel32.TerminateJobObject = mock.Mock()
        mock_ctypes.windll.kernel32.CloseHandle = mock.Mock()
        res1 = await subproc_mod._terminate_process_tree(fake_proc, job_handle=4242)

    assert res1 is None
    mock_sp_run.assert_called_once()
    assert len(observed_threads) == 1
    assert observed_threads[0] != event_loop_thread_id
    call_args, call_kwargs = mock_sp_run.call_args
    assert call_args[0] == ["taskkill", "/F", "/T", "/PID", "99999"]
    assert call_kwargs.get("timeout") == 5.0
    mock_ctypes.windll.kernel32.TerminateJobObject.assert_called_once_with(4242, 1)
    mock_ctypes.windll.kernel32.CloseHandle.assert_called_once_with(4242)
    fake_proc.kill.assert_called_once()
    fake_proc.wait.assert_awaited_once()

    # Case 2: win32 taskkill OSError swallowed cleanly + job_handle=None -> still kills and awaits proc
    fake_proc2 = SimpleNamespace(pid=88888, returncode=None)
    fake_proc2.kill = mock.Mock()
    fake_proc2.wait = mock.AsyncMock(return_value=0)
    with (
        mock.patch.object(subproc_mod.sys, "platform", "win32"),
        mock.patch.object(subproc_mod, "ctypes", create=True) as mock_ctypes2,
        mock.patch("subprocess.run", side_effect=OSError("taskkill missing")),
    ):
        res2 = await subproc_mod._terminate_process_tree(fake_proc2, job_handle=None)
    assert res2 is None
    mock_ctypes2.windll.kernel32.TerminateJobObject.assert_not_called()
    fake_proc2.kill.assert_called_once()
    fake_proc2.wait.assert_awaited_once()

    # Case 3: POSIX branch -> uses os.killpg(pid, SIGKILL) and awaits proc without calling subprocess.run
    fake_proc3 = SimpleNamespace(pid=77777, returncode=None)
    fake_proc3.kill = mock.Mock()
    fake_proc3.wait = mock.AsyncMock(return_value=0)
    with (
        mock.patch.object(subproc_mod.sys, "platform", "linux"),
        mock.patch.object(subproc_mod.os, "killpg", create=True) as mock_killpg,
        mock.patch("subprocess.run") as mock_sp_posix,
    ):
        res3 = await subproc_mod._terminate_process_tree(fake_proc3, job_handle=None)
    assert res3 is None
    mock_sp_posix.assert_not_called()
    mock_killpg.assert_called_once_with(77777, signal.SIGKILL)
    fake_proc3.wait.assert_awaited_once()
