"""TDD tests for CodeGraph / CPG / OKF / Workflow round-2 review findings."""

from __future__ import annotations

import ast
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from adk_dev_flow.ast_graph import CodeGraph, audit_ast_diff
from adk_dev_flow.cpg import CpgBuilder, _get_call_name
from adk_dev_flow.mcp_server import FlowService
from adk_dev_flow.models import AtomicTask, SpecContract


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
        **kwargs,
    )


def _init_git_repo(repo: Path) -> None:
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "TestRunner")
    _git(repo, "config", "user.email", "test@adk.local")


class TestP1CpgBuilderAndAuditTaint(unittest.TestCase):
    def test_try_with_async_for_and_match_preserve_dfg_and_taint(self) -> None:
        code = (
            "import os\n"
            "def run_try(user_input):\n"
            "    try:\n"
            "        cmd = f'echo {user_input}'\n"
            "        os.system(cmd)\n"
            "    except Exception:\n"
            "        pass\n\n"
            "def run_with(ctx_factory, user_payload):\n"
            "    with ctx_factory(user_payload) as handle:\n"
            "        eval(handle)\n\n"
            "async def run_async_for(items):\n"
            "    async for item in items:\n"
            "        exec(item)\n"
        )
        report = audit_ast_diff("", code, file_path="src/handlers.py")
        self.assertTrue(
            any("`user_input`" in msg and "os.system" in msg for msg in report.dangerous_nodes),
            f"try 块内的污点链被断掉: {report.dangerous_nodes}",
        )
        self.assertTrue(
            any("`user_payload`" in msg and "eval" in msg for msg in report.dangerous_nodes),
            f"with ... as 块内的污点链被断掉: {report.dangerous_nodes}",
        )
        self.assertTrue(
            any("`items`" in msg and "exec" in msg for msg in report.dangerous_nodes),
            f"async for 块内的污点链被断掉: {report.dangerous_nodes}",
        )

    def test_nested_function_scope_isolation_and_closure_capture(self) -> None:
        code = (
            "def outer_shadow(outer_safe):\n"
            "    def inner(inner_tainted):\n"
            "        return eval(inner_tainted)\n"
            "    return outer_safe, inner\n\n"
            "def outer_same_name(user_in):\n"
            "    def inner_same(x):\n"
            "        return eval(x)\n"
            "    return user_in, inner_same\n\n"
            "def outer_closure(user_expr):\n"
            "    def inner_closure():\n"
            "        return eval(user_expr)\n"
            "    return inner_closure\n"
        )
        report = audit_ast_diff("", code, file_path="src/nested.py")
        self.assertTrue(
            any("`inner_tainted`" in msg for msg in report.dangerous_nodes),
            f"嵌套函数独立形参污点漏报: {report.dangerous_nodes}",
        )
        self.assertFalse(
            any("`outer_safe`" in msg for msg in report.dangerous_nodes),
            f"outer_safe 不应受嵌套函数误污染: {report.dangerous_nodes}",
        )
        self.assertFalse(
            any("`user_in`" in msg for msg in report.dangerous_nodes),
            f"user_in 不应串联到 inner_same(x): {report.dangerous_nodes}",
        )
        self.assertTrue(
            any("`x`" in msg for msg in report.dangerous_nodes),
            f"inner_same 的形参 x 污点漏报: {report.dangerous_nodes}",
        )
        self.assertTrue(
            any("`user_expr`" in msg for msg in report.dangerous_nodes),
            f"闭包捕获外层参数 user_expr 的污点漏报: {report.dangerous_nodes}",
        )

    def test_os_popen_direct_and_tainted_import_sink_symmetry(self) -> None:
        literal_popen = (
            "import os\n"
            "def list_dir():\n"
            "    return os.popen('ls').read()\n"
        )
        rep1 = audit_ast_diff("", literal_popen, file_path="src/shell.py")
        self.assertTrue(
            any("os.popen" in msg for msg in rep1.dangerous_nodes),
            f"直接调用 os.popen 必须被 Section 3 拦截: {rep1.dangerous_nodes}",
        )

        tainted_import = (
            "def dynamic_load(mod_name):\n"
            "    alias = mod_name\n"
            "    return __import__(alias)\n"
        )
        rep2 = audit_ast_diff("", tainted_import, file_path="src/loader.py")
        self.assertTrue(
            any("污点" in msg and "`mod_name`" in msg and "__import__" in msg for msg in rep2.dangerous_nodes),
            f"DFG 污点汇聚到 __import__ 必须被检测: {rep2.dangerous_nodes}",
        )

    def test_trace_data_flow_exact_var_match_no_substring_false_positive(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td).resolve()
            (repo / "src").mkdir(parents=True)
            (repo / "src" / "a.py").write_text(
                "def check(src_token):\n"
                "    valid = bool(src_token)\n"
                "    return valid\n",
                encoding="utf-8",
            )
            (repo / "src" / "b.py").write_text(
                "def forward(src_val):\n"
                "    dst_val = src_val\n"
                "    return dst_val\n",
                encoding="utf-8",
            )
            with CodeGraph(repo) as cg:
                cg.index_repo()
                # "id" is a substring of "valid" — must NOT falsely match
                self.assertEqual(cg.trace_data_flow("src_token", "id", rel_path="src/a.py"), [])
                edges = cg.trace_data_flow("src_val", "dst_val")
                self.assertTrue(
                    len(edges) >= 1 and edges[-1].target_var == "dst_val",
                    f"跨文件未指定 rel_path 时必须继续搜索到匹配的 b.py: {edges}",
                )


class TestP1SnapshotsAndIgnoreBoundary(unittest.TestCase):
    def test_historical_sync_git_ignores_plugin_bundle_using_commit_tree_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td).resolve()
            _init_git_repo(repo)
            bundle_dir = repo / "plugin" / "mybundle"
            bundle_dir.mkdir(parents=True)
            (bundle_dir / "helper.py").write_text("def pkg_fn():\n    return 1\n", encoding="utf-8")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "commit 1: plain python package under plugin/")
            c1 = _git(repo, "rev-parse", "HEAD").stdout.strip()

            # Commit 2 turns plugin/mybundle into an IDE plugin bundle on disk / HEAD
            (bundle_dir / "plugin.json").write_text('{"name": "mybundle"}', encoding="utf-8")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "commit 2: add plugin.json")

            with CodeGraph(repo) as cg:
                cg.sync_git(commit_sha=c1)
                self.assertIn(
                    "plugin/mybundle/helper.py",
                    cg.file_index,
                    "历史 commit C1 尚未生成 plugin.json，sync_git(c1) 不应窥探工作区磁盘把文件忽略",
                )

    def test_flow_lock_spec_sees_uncommitted_working_tree_files(self) -> None:
        from adk_dev_flow.forge_client import GitLabClient
        from adk_dev_flow.state_store import StateStore

        with tempfile.TemporaryDirectory() as td:
            repo = Path(td).resolve()
            _init_git_repo(repo)
            (repo / "src" / "pkg").mkdir(parents=True)
            (repo / "tests").mkdir(parents=True)
            (repo / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
            (repo / "src" / "pkg" / "core.py").write_text(
                "def compute(v: int) -> int:\n    return v + 1\n",
                encoding="utf-8",
            )
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "init")

            # Uncommitted new test & caller in working tree before flow_lock_spec
            (repo / "tests" / "test_compute.py").write_text(
                "from pkg.core import compute\n\ndef test_compute():\n    assert compute(1) == 2\n",
                encoding="utf-8",
            )
            store = StateStore(repo)
            svc = FlowService(repo, store, GitLabClient())
            run_id = "lock-wt-01"
            store.create_run(run_id, issue_iid=77)
            spec = SpecContract(
                issue_iid=77,
                title="Lock test",
                summary="Check uncommitted caller impact",
                allowed_paths=["src/pkg/core.py"],
                acceptance_test_path="tests/test_compute.py",
                acceptance_test_code="def test_compute():\n    assert True\n",
                require_tdd_red=False,
                require_mutation_gate=False,
                tasks=[
                    AtomicTask(
                        id="T1",
                        title="Update compute",
                        description="Update compute",
                        target_files=["src/pkg/core.py"],
                    )
                ],
            )
            res = svc.flow_lock_spec(run_id, spec, strict_prelock=False)
            self.assertEqual(res.get("status"), "SPEC_LOCKED", res)
            ast_impact = res.get("ast_impact") or {}
            self.assertIn(
                "tests/test_compute.py",
                ast_impact.get("impacted_test_files", []),
                f"flow_lock_spec 必须识别工作区未提交的受影响测试: {ast_impact}",
            )


class TestP1CriticWorkingTreeDocSync(unittest.IsolatedAsyncioTestCase):
    async def test_publish_mr_doc_cg_indexes_uncommitted_worktree_python_changes(self) -> None:
        from adk_dev_flow.forge_client import GitLabClient
        from adk_dev_flow.state_store import StateStore
        from adk_dev_flow.workflow import build_dev_workflow

        with tempfile.TemporaryDirectory() as td:
            repo = Path(td).resolve()
            _init_git_repo(repo)
            (repo / "src" / "calc").mkdir(parents=True)
            (repo / "docs").mkdir(parents=True)
            (repo / "tests").mkdir(parents=True)
            (repo / "src" / "calc" / "__init__.py").write_text("", encoding="utf-8")
            (repo / "src" / "calc" / "mod.py").write_text("def base_fn():\n    return 1\n", encoding="utf-8")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "baseline")

            store = StateStore(repo)
            forge = GitLabClient()
            run_id = "doc-wt-01"
            store.create_run(run_id, issue_iid=99)
            spec = SpecContract(
                issue_iid=99,
                title="Add new_helper and doc",
                summary="Sync doc with uncommitted python symbol",
                allowed_paths=["src/calc/", "docs/"],
                acceptance_test_path="tests/test_wt.py",
                acceptance_test_code="def test_wt():\n    assert True\n",
                require_tdd_red=False,
                require_mutation_gate=False,
                tasks=[AtomicTask(id="T1", title="Impl", description="Impl", target_files=["src/calc/mod.py"])],
            )
            store.update_run(run_id, status="SPEC_LOCKED", spec_json=spec.model_dump_json())

            wf = build_dev_workflow(repo, store, forge, run_id=run_id)
            prep_node = next(
                item
                for edge in wf.edges
                for item in (edge if isinstance(edge, (list, tuple)) else [edge])
                if callable(item) and item.__name__ == "prepare_worktree_node"
            )
            publish_node = next(
                sub
                for edge in wf.edges
                for item in (edge if isinstance(edge, (list, tuple)) else [edge])
                for sub in (item.values() if isinstance(item, dict) else [item])
                if callable(sub) and sub.__name__ == "publish_mr_node"
            )
            import json

            prep_out = await prep_node(json.dumps({"spec": spec.model_dump()}))
            wt = Path(prep_out["worktree"])

            # Committed base change to trigger changed_files check
            (wt / "src" / "calc" / "mod.py").write_text(
                "def base_fn():\n    return 2\n",
                encoding="utf-8",
            )
            _git(wt, "add", "src/calc/mod.py")
            _git(wt, "commit", "-m", "update base_fn")

            # Uncommitted addition of new_helper in mod.py + uncommitted doc referencing it
            (wt / "src" / "calc" / "mod.py").write_text(
                "def base_fn():\n    return 2\n\n"
                "def new_helper():\n    return 3\n",
                encoding="utf-8",
            )
            (wt / "docs").mkdir(parents=True, exist_ok=True)
            (wt / "docs" / "calc.md").write_text(
                "---\n"
                "type: ArchitectureDoc\n"
                "title: 'Calc Arch'\n"
                "status: active\n"
                "date: '2026-11-29'\n"
                "code_refs:\n"
                "  - src/calc/mod.py\n"
                "  - calc.mod:new_helper\n"
                "---\n\n# Calc\nUses `calc.mod:new_helper`.\n",
                encoding="utf-8",
            )
            store.update_run(run_id, status="VERIFYING")
            res = await publish_node(prep_out)
            self.assertNotEqual(
                res.get("status"),
                "ESCALATED",
                f"工作区未提交的 Python 新增符号与工作区文档同步一致，不应被 HEAD-only doc_cg.sync_git() 误杀: {res}",
            )


class TestP2CasResolutionAndP3Hygiene(unittest.TestCase):
    def test_sync_git_uses_commit_snapshot_cache_and_persists_cpg_edges(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td).resolve()
            _init_git_repo(repo)
            (repo / "mod_a.py").write_text("def func_a():\n    return 1\n", encoding="utf-8")
            (repo / "mod_b.py").write_text(
                "from mod_a import func_a\n\ndef func_b():\n    return func_a()\n",
                encoding="utf-8",
            )
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "init")

            with CodeGraph(repo) as cg:
                stats1 = cg.sync_git()
                self.assertEqual(stats1["parsed_files"], 2)

                # cpg_edges must be populated cleanly in store
                call_edges = cg.store.get_edges(edge_kind="CALL")
                import_edges = cg.store.get_edges(edge_kind="IMPORT")
                self.assertTrue(
                    any(e.source_symbol == "mod_b:func_b" and e.target_symbol == "mod_a:func_a" for e in call_edges),
                    f"cpg_edges 应持久化 CALL 边: {call_edges}",
                )
                self.assertTrue(
                    any(e.source_symbol == "mod_b.py" and e.target_symbol == "mod_a.py" for e in import_edges),
                    f"cpg_edges 应持久化 IMPORT 边: {import_edges}",
                )

                # Second sync on the exact same HEAD must read get_commit_snapshot instead of running git ls-tree
                orig_run = subprocess.run
                ls_tree_calls = {"count": 0}

                def tracked_run(cmd, *args, **kwargs):
                    if isinstance(cmd, (list, tuple)) and len(cmd) >= 2 and cmd[0] == "git" and cmd[1] == "ls-tree":
                        ls_tree_calls["count"] += 1
                    return orig_run(cmd, *args, **kwargs)

                with patch("subprocess.run", side_effect=tracked_run):
                    stats2 = cg.sync_git()

                self.assertEqual(ls_tree_calls["count"], 0, "命中 cpg_commit_snapshots 时不应重复执行 git ls-tree")
                self.assertEqual(stats2["parsed_files"], 0)
                self.assertEqual(stats2["cached_hits"], 2)

                # Modify mod_b.py so func_b stops calling func_a and verify stale CALL edges are removed
                (repo / "mod_b.py").write_text("def func_b():\n    return 42\n", encoding="utf-8")
                _git(repo, "add", "mod_b.py")
                _git(repo, "commit", "-m", "remove call")
                cg.sync_git()
                updated_calls = cg.store.get_edges(source_symbol="mod_b:func_b", edge_kind="CALL")
                self.assertEqual(updated_calls, [], f"文件更新后旧 cpg_edges 必须清除: {updated_calls}")

    def test_class_query_expands_methods_and_focused_excludes_type_checking_only_importers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td).resolve()
            (repo / "src" / "pkg").mkdir(parents=True)
            (repo / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
            (repo / "src" / "pkg" / "engine.py").write_text(
                "class Engine:\n"
                "    def run(self) -> int:\n"
                "        return 1\n",
                encoding="utf-8",
            )
            (repo / "src" / "pkg" / "caller.py").write_text(
                "from pkg.engine import Engine\n\n"
                "def use_engine(e: Engine) -> int:\n"
                "    return e.run()\n",
                encoding="utf-8",
            )
            (repo / "src" / "pkg" / "typing_only.py").write_text(
                "from typing import TYPE_CHECKING\n"
                "if TYPE_CHECKING:\n"
                "    from pkg.engine import Engine\n\n"
                "def noop() -> None:\n"
                "    pass\n",
                encoding="utf-8",
            )
            with CodeGraph(repo) as cg:
                cg.index_repo()
                cls_rep = cg.analyze_impact(["pkg.engine:Engine"])
                self.assertIn(
                    "pkg.caller:use_engine",
                    cls_rep.impacted_callers,
                    f"查询类符号时应展开其成员方法调用方: {cls_rep.impacted_callers}",
                )
                self.assertIn("src/pkg/caller.py", cls_rep.focused_allowed_paths)

                file_rep = cg.analyze_impact(["src/pkg/engine.py"])
                self.assertIn("src/pkg/caller.py", file_rep.focused_allowed_paths)
                self.assertNotIn(
                    "src/pkg/typing_only.py",
                    file_rep.focused_allowed_paths,
                    f"仅 TYPE_CHECKING 导入方不应进入 focused_allowed_paths: {file_rep.focused_allowed_paths}",
                )

    def test_import_alias_chained_return_self_attr_rebind_and_subscript_call_name(self) -> None:
        # Subscript after Call should not emit "[0].strip"
        expr = ast.parse("res.split()[0].strip()", mode="eval").body
        assert isinstance(expr, ast.Call)
        self.assertEqual(_get_call_name(expr.func), "strip")

        with tempfile.TemporaryDirectory() as td:
            repo = Path(td).resolve()
            (repo / "src" / "pkg").mkdir(parents=True)
            (repo / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
            (repo / "src" / "pkg" / "store.py").write_text(
                "class Store:\n"
                "    def get_run(self, rid: str) -> str:\n"
                "        return rid\n",
                encoding="utf-8",
            )
            (repo / "src" / "pkg" / "worker.py").write_text(
                "from pkg.store import Store as St\n\n"
                "def _make_store() -> St:\n"
                "    return St()\n\n"
                "class Worker:\n"
                "    def __init__(self, store: St) -> None:\n"
                "        self.store = store\n\n"
                "    def via_self_attr(self) -> str:\n"
                "        return self.store.get_run('r1')\n\n"
                "def via_alias() -> str:\n"
                "    s = St()\n"
                "    return s.get_run('r2')\n\n"
                "def via_chain() -> str:\n"
                "    return _make_store().get_run('r3')\n\n"
                "def via_rebind(flag: bool) -> None:\n"
                "    x = St()\n"
                "    x = get_other()\n"
                "    x.get_run('r4')\n\n"
                "def get_other():\n"
                "    return object()\n",
                encoding="utf-8",
            )
            with CodeGraph(repo) as cg:
                cg.index_repo()
                callers = cg.reverse_symbol_calls.get("pkg.store:Store.get_run", set())
                self.assertIn("pkg.worker:via_alias", callers, f"导入别名解析失败: {callers}")
                self.assertIn("pkg.worker:via_chain", callers, f"链式返回类型解析失败: {callers}")
                self.assertIn("pkg.worker:Worker.via_self_attr", callers, f"self.attr 调用解析失败: {callers}")
                self.assertNotIn("pkg.worker:via_rebind", callers, f"变量重新赋值后未清除旧类型绑定: {callers}")

    def test_multiline_noqa_branch_def_use_for_loop_and_no_duplicate_import(self) -> None:
        # Duplicate import check
        ast_graph_src = (
            Path(__file__).resolve().parents[1]
            / "packages"
            / "adk-flow-graph"
            / "src"
            / "adk_flow_graph"
            / "ast_graph.py"
        ).read_text(encoding="utf-8")
        tree = ast.parse(ast_graph_src)
        path_imports = [
            node
            for node in tree.body
            if isinstance(node, ast.ImportFrom)
            and node.module == "pathlib"
            and any(a.name == "Path" for a in node.names)
        ]
        self.assertEqual(len(path_imports), 1, f"ast_graph.py 存在重复的 Path 导入: {len(path_imports)}")

        # Multiline # noqa: adk-ast on closing paren
        multiline_suppressed = (
            "import subprocess\n"
            "def f(cmd):\n"
            "    return subprocess.run(\n"
            "        cmd,\n"
            "        shell=True,\n"
            "    )  # noqa: adk-ast\n"
        )
        rep = audit_ast_diff("", multiline_suppressed, file_path="src/ok.py")
        self.assertFalse(rep.has_issues, f"多行调用闭合行上的 # noqa: adk-ast 应生效: {rep.dangerous_nodes}")

        # If/else reaching-def preservation & for-loop def_use
        code = (
            "def f(flag, items):\n"
            "    if flag:\n"
            "        x = 1\n"
            "    else:\n"
            "        x = 2\n"
            "    for it in items:\n"
            "        use(it)\n"
            "    return x\n"
        )
        builder = CpgBuilder(code, file_path="src/dfg.py")
        _, _, dfg_edges = builder.build(ast.parse(code))
        x_ret_lines = {
            e.source_line
            for e in dfg_edges
            if e.source_var == "x" and e.target_var == "<return>"
        }
        self.assertEqual(x_ret_lines, {3, 5}, f"if/else 汇聚应保留两条定义到达行: {dfg_edges}")
        self.assertTrue(
            any(e.source_var == "items" and e.target_var == "it" for e in dfg_edges),
            f"for 循环应记录 items -> it 数据流边: {dfg_edges}",
        )


if __name__ == "__main__":
    unittest.main()
