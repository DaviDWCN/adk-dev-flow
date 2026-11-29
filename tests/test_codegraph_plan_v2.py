"""TDD Red tests for the 4-phase CodeGraph improvement plan."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from adk_dev_flow.ast_graph import CodeGraph
from adk_dev_flow.cpg import CpgStore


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


class _TempGitRepoTest(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.repo = Path(self._td.name).resolve()
        _init_git_repo(self.repo)
        (self.repo / "src" / "pkg").mkdir(parents=True)
        (self.repo / "tests").mkdir(parents=True)
        (self.repo / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")

    def tearDown(self) -> None:
        self._td.cleanup()

    def _commit_all(self, msg: str = "commit") -> str:
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", msg)
        return _git(self.repo, "rev-parse", "HEAD").stdout.strip()


class TestPhase1HotSyncOptimization(_TempGitRepoTest):
    def test_sync_working_tree_builds_dependencies_only_once(self) -> None:
        (self.repo / "src" / "pkg" / "core.py").write_text(
            "def ping() -> int:\n    return 1\n", encoding="utf-8"
        )
        self._commit_all("init")
        (self.repo / "src" / "pkg" / "core.py").write_text(
            "def ping() -> int:\n    return 2\n", encoding="utf-8"
        )

        orig_build = CodeGraph._build_dependencies
        calls = {"count": 0}

        def spy_build(cg_self: CodeGraph, *args, **kwargs) -> None:
            calls["count"] += 1
            return orig_build(cg_self, *args, **kwargs)

        with CodeGraph(self.repo) as cg, patch.object(
            CodeGraph, "_build_dependencies", autospec=True, side_effect=spy_build
        ):
            cg.sync_working_tree()

        self.assertEqual(
            calls["count"],
            1,
            f"sync_working_tree 不应触发两次 _build_dependencies (实际 {calls['count']} 次)",
        )

    def test_clean_sync_git_skips_redundant_edge_table_rewrite(self) -> None:
        (self.repo / "src" / "pkg" / "a.py").write_text(
            "def fn_a() -> int:\n    return 1\n", encoding="utf-8"
        )
        (self.repo / "src" / "pkg" / "b.py").write_text(
            "from pkg.a import fn_a\n\ndef fn_b() -> int:\n    return fn_a()\n",
            encoding="utf-8",
        )
        self._commit_all("init")

        orig_replace = CpgStore.replace_repo_edges
        writes = {"count": 0}

        def spy_replace(store_self: CpgStore, edges, active_blobs) -> None:
            writes["count"] += 1
            return orig_replace(store_self, edges, active_blobs)

        with CodeGraph(self.repo) as cg, patch.object(
            CpgStore, "replace_repo_edges", autospec=True, side_effect=spy_replace
        ):
            cg.sync_git()
            self.assertEqual(writes["count"], 1)
            cg.sync_git()
            self.assertEqual(
                writes["count"],
                1,
                "同一 commit 的纯净 sync_git 不应重复重写 cpg_edges",
            )


class TestPhase2CallSemanticsAndHunkNarrowing(_TempGitRepoTest):
    def test_chained_literal_and_binop_receivers_do_not_leak_bare_names(self) -> None:
        (self.repo / "src" / "pkg" / "text_ops.py").write_text(
            "def strip(val: str) -> str:\n    return val\n\n"
            "def write_text(val: str) -> None:\n    pass\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "pkg" / "consumer.py").write_text(
            "def make_path():\n    return None\n\n"
            "def process(p, items):\n"
            "    s = '\\n'.join(items)\n"
            "    (p / 'out.txt').write_text(s)\n"
            "    return make_path().strip()\n",
            encoding="utf-8",
        )
        self._commit_all("init")

        with CodeGraph(self.repo) as cg:
            cg.sync_git()
            self.assertNotIn(
                "pkg.consumer:process",
                cg.reverse_symbol_calls.get("pkg.text_ops:strip", set()),
                "复杂接收者的 .strip() 不应退化为裸名误连仓库内 strip 函数",
            )
            self.assertNotIn(
                "pkg.consumer:process",
                cg.reverse_symbol_calls.get("pkg.text_ops:write_text", set()),
                "(p / 'out.txt').write_text() 不应退化为裸名误连仓库内 write_text 函数",
            )
            unresolved = cg.unresolved_calls.get("pkg.consumer:process", set())
            self.assertNotIn("strip", unresolved)
            self.assertNotIn("write_text", unresolved)

    def test_external_calls_filtered_and_resolution_metrics_exposed(self) -> None:
        (self.repo / "src" / "pkg" / "svc.py").write_text(
            "import json\n"
            "import pytest\n\n"
            "def helper(v: int) -> int:\n    return v + 1\n\n"
            "def run(payload: dict, hook) -> str:\n"
            "    n = len(payload)\n"
            "    hook.custom_dispatch(n)\n"
            "    with pytest.raises(ValueError):\n"
            "        helper(n)\n"
            "    return json.dumps({'n': n})\n",
            encoding="utf-8",
        )
        self._commit_all("init")

        with CodeGraph(self.repo) as cg:
            cg.sync_git()
            ext = cg.external_calls.get("pkg.svc:run", set())
            unres = cg.unresolved_calls.get("pkg.svc:run", set())
            self.assertIn("len", ext)
            self.assertIn("json.dumps", ext)
            self.assertIn("pytest.raises", ext)
            self.assertNotIn("len", unres)
            self.assertNotIn("json.dumps", unres)
            self.assertNotIn("pytest.raises", unres)
            self.assertIn("hook.custom_dispatch", unres)

            metrics = cg.get_resolution_metrics()
            self.assertGreaterEqual(metrics["internal_resolved"], 1)
            self.assertGreaterEqual(metrics["external_ignored"], 3)
            self.assertIn("internal_resolution_rate", metrics)

    def test_changed_lines_and_auto_narrow_from_git_shrink_hub_focused_paths(self) -> None:
        (self.repo / "src" / "pkg" / "hub.py").write_text(
            "def func_a(x: int) -> int:\n"
            "    return x + 1\n\n"
            "def func_b(y: int) -> int:\n"
            "    return y * 2\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "pkg" / "caller_a.py").write_text(
            "from pkg.hub import func_a\n\ndef use_a() -> int:\n    return func_a(1)\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "pkg" / "caller_b.py").write_text(
            "from pkg.hub import func_b\n\ndef use_b() -> int:\n    return func_b(2)\n",
            encoding="utf-8",
        )
        (self.repo / "tests" / "test_a.py").write_text(
            "from pkg.hub import func_a\n\ndef test_a() -> None:\n    assert func_a(1) == 2\n",
            encoding="utf-8",
        )
        (self.repo / "tests" / "test_import_only.py").write_text(
            "import pkg.hub\n\ndef test_smoke() -> None:\n    assert pkg.hub is not None\n",
            encoding="utf-8",
        )
        self._commit_all("init hub")

        # Edit ONLY func_a in working tree
        (self.repo / "src" / "pkg" / "hub.py").write_text(
            "def func_a(x: int) -> int:\n"
            "    return x + 10\n\n"
            "def func_b(y: int) -> int:\n"
            "    return y * 2\n",
            encoding="utf-8",
        )

        with CodeGraph(self.repo) as cg:
            cg.sync_working_tree()
            narrow = cg.analyze_impact(
                ["src/pkg/hub.py"],
                changed_lines={"src/pkg/hub.py": [(2, 2)]},
            )
            self.assertIn("src/pkg/caller_a.py", narrow.focused_allowed_paths)
            self.assertIn("tests/test_a.py", narrow.focused_allowed_paths)
            self.assertNotIn("src/pkg/caller_b.py", narrow.focused_allowed_paths)
            self.assertNotIn("tests/test_import_only.py", narrow.focused_allowed_paths)
            self.assertIn("src/pkg/caller_a.py", narrow.focused_production_paths)
            self.assertNotIn("tests/test_a.py", narrow.focused_production_paths)
            self.assertIn("tests/test_a.py", narrow.focused_test_paths)

            auto_narrow = cg.analyze_impact(["src/pkg/hub.py"], auto_narrow_from_git=True)
            self.assertIn("src/pkg/caller_a.py", auto_narrow.focused_allowed_paths)
            self.assertNotIn("src/pkg/caller_b.py", auto_narrow.focused_allowed_paths)


class TestPhase3LazyFlowAndCrossMethodInference(_TempGitRepoTest):
    def test_lazy_flow_loading_skips_cfg_dfg_on_impact_only_sync(self) -> None:
        (self.repo / "src" / "pkg" / "flow.py").write_text(
            "def transform(user_in: str) -> str:\n"
            "    cleaned = user_in.strip()\n"
            "    return cleaned\n",
            encoding="utf-8",
        )
        self._commit_all("init flow")

        # Warm DB first
        with CodeGraph(self.repo) as cg:
            cg.sync_git()

        orig_get_flow = CpgStore.get_blob_flow
        flow_reads = {"count": 0}

        def spy_flow(store_self: CpgStore, blob_oid: str):
            flow_reads["count"] += 1
            return orig_get_flow(store_self, blob_oid)

        with CodeGraph(self.repo) as cg2, patch.object(
            CpgStore, "get_blob_flow", autospec=True, side_effect=spy_flow
        ):
            cg2.sync_git()
            rep = cg2.analyze_impact(["src/pkg/flow.py"])
            self.assertIn("src/pkg/flow.py", rep.focused_allowed_paths)
            self.assertEqual(
                flow_reads["count"],
                0,
                "仅做 sync_git + analyze_impact 不应解压 CFG/DFG 载荷",
            )
            edges = cg2.trace_data_flow("user_in", "cleaned", rel_path="src/pkg/flow.py")
            self.assertGreaterEqual(len(edges), 1)
            self.assertGreaterEqual(flow_reads["count"], 1)

    def test_cross_method_self_attr_and_external_base_methods(self) -> None:
        (self.repo / "src" / "pkg" / "client.py").write_text(
            "class ApiClient:\n"
            "    def fetch(self) -> dict:\n"
            "        return {}\n",
            encoding="utf-8",
        )
        # Note: test_run appears BEFORE setUp in source order!
        (self.repo / "src" / "pkg" / "runner.py").write_text(
            "from pydantic import BaseModel\n"
            "from pkg.client import ApiClient\n\n"
            "class ItemModel(BaseModel):\n"
            "    name: str\n\n"
            "class Runner:\n"
            "    def test_run(self, m: ItemModel):\n"
            "        data = self.client.fetch()\n"
            "        return m.model_dump(), data\n\n"
            "    def setUp(self) -> None:\n"
            "        self.client = ApiClient()\n",
            encoding="utf-8",
        )
        self._commit_all("init runner")

        with CodeGraph(self.repo) as cg:
            cg.sync_git()
            callers = cg.reverse_symbol_calls.get("pkg.client:ApiClient.fetch", set())
            self.assertIn(
                "pkg.runner:Runner.test_run",
                callers,
                f"在后文 setUp/init 中赋值的 self.client 类型应跨方法传递到 test_run: {callers}",
            )
            unres = cg.unresolved_calls.get("pkg.runner:Runner.test_run", set())
            self.assertNotIn("ItemModel.model_dump", unres)

    def test_generic_method_suffix_does_not_falsely_link_without_import(self) -> None:
        (self.repo / "src" / "pkg" / "holder.py").write_text(
            "class ResourceHolder:\n    def close(self) -> None:\n        pass\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "pkg" / "unrelated.py").write_text(
            "def get_handle():\n    return None\n\n"
            "def teardown(handle) -> None:\n    handle.close()\n    get_handle().close()\n",
            encoding="utf-8",
        )
        self._commit_all("init")

        with CodeGraph(self.repo) as cg:
            cg.sync_git()
            self.assertNotIn(
                "pkg.unrelated:teardown",
                cg.reverse_symbol_calls.get("pkg.holder:ResourceHolder.close", set()),
                "未导入 holder 且通用方法名 .close() 不得通过 suffix_matches 误连",
            )


class TestPhase4NonPythonResourceGraph(_TempGitRepoTest):
    def test_resource_scanner_links_toml_json_html_js_ts_and_impact(self) -> None:
        (self.repo / "src" / "pkg" / "cli.py").write_text(
            "def main() -> int:\n    return 0\n", encoding="utf-8"
        )
        (self.repo / "pyproject.toml").write_text(
            '[project]\nname = "demo"\n[project.scripts]\ndemocli = "pkg.cli:main"\n',
            encoding="utf-8",
        )
        res_dir = self.repo / "mod" / "demo-ui"
        (res_dir / "hooks").mkdir(parents=True)
        (res_dir / "assets").mkdir(parents=True)
        (res_dir / "hooks" / "hooks.json").write_text(
            '{"entry": "hooks/register.ts", "view": "assets/panel.html"}',
            encoding="utf-8",
        )
        (res_dir / "assets" / "lib.js").write_text(
            "export const helper = () => 1;\n", encoding="utf-8"
        )
        (res_dir / "assets" / "app.js").write_text(
            "import { helper } from './lib.js';\nconsole.log(helper());\n",
            encoding="utf-8",
        )
        (res_dir / "hooks" / "register.ts").write_text(
            "import '../assets/app.js';\n",
            encoding="utf-8",
        )
        (res_dir / "assets" / "panel.html").write_text(
            "<html><body><script src='./app.js'></script></body></html>\n",
            encoding="utf-8",
        )
        self._commit_all("init resources")

        with CodeGraph(self.repo) as cg:
            cg.sync_git()
            cli_rep = cg.analyze_impact(["src/pkg/cli.py"])
            self.assertIn("pyproject.toml", cli_rep.impacted_resources)

            lib_rep = cg.analyze_impact(["mod/demo-ui/assets/lib.js"])
            self.assertIn("mod/demo-ui/assets/app.js", lib_rep.impacted_resources)
            self.assertIn("mod/demo-ui/assets/panel.html", lib_rep.impacted_resources)

            ts_rep = cg.analyze_impact(["mod/demo-ui/hooks/register.ts"])
            self.assertIn("mod/demo-ui/hooks/hooks.json", ts_rep.impacted_resources)

    def test_exposed_endpoints_link_html_and_ts_to_python_route_handler(self) -> None:
        (self.repo / "src" / "pkg" / "server.py").write_text(
            "def register_routes():\n    return ['/api/jobs', '/api/jobs/run']\n",
            encoding="utf-8",
        )
        (self.repo / "assets").mkdir(parents=True)
        (self.repo / "assets" / "panel.html").write_text(
            "<html><script>fetch('/api/jobs');</script></html>\n",
            encoding="utf-8",
        )
        (self.repo / "hooks").mkdir(parents=True)
        (self.repo / "hooks" / "bridge.ts").write_text(
            "export const poll = () => http.fetch('/api/jobs/run');\n",
            encoding="utf-8",
        )
        self._commit_all("init endpoint links")

        with CodeGraph(self.repo) as cg:
            cg.sync_git()
            rep = cg.analyze_impact(["src/pkg/server.py"])
            self.assertIn("assets/panel.html", rep.impacted_resources)
            self.assertIn("hooks/bridge.ts", rep.impacted_resources)

    def test_toml_readme_not_misclassified_as_python_symbol(self) -> None:
        (self.repo / "README.md").write_text("# Demo\n", encoding="utf-8")
        (self.repo / "pyproject.toml").write_text(
            '[project]\nname = "demo"\nreadme = "README.md"\n',
            encoding="utf-8",
        )
        self._commit_all("init toml")

        with CodeGraph(self.repo) as cg:
            cg.sync_git()
            scan = cg.resource_index["pyproject.toml"]
            self.assertNotIn("README.md", scan.referenced_symbols)

    def test_stdlib_class_methods_classified_as_external(self) -> None:
        (self.repo / "src" / "pkg" / "tmp_use.py").write_text(
            "import tempfile\n\n"
            "def clean_dir() -> None:\n"
            "    td = tempfile.TemporaryDirectory()\n"
            "    td.cleanup()\n",
            encoding="utf-8",
        )
        self._commit_all("init tmp")

        with CodeGraph(self.repo) as cg:
            cg.sync_git()
            unres = cg.unresolved_calls.get("pkg.tmp_use:clean_dir", set())
            ext = cg.external_calls.get("pkg.tmp_use:clean_dir", set())
            self.assertNotIn("TemporaryDirectory.cleanup", unres)
            self.assertIn("TemporaryDirectory.cleanup", ext)

    def test_mcp_flow_analyze_impact_supports_auto_narrow_from_git(self) -> None:
        from adk_dev_flow.forge_client import GitLabClient
        from adk_dev_flow.mcp_server import FlowService
        from adk_dev_flow.state_store import StateStore

        (self.repo / "src" / "pkg" / "hub.py").write_text(
            "def fn_one(x: int) -> int:\n"
            "    return x + 1\n\n"
            "def fn_two(y: int) -> int:\n"
            "    return y + 2\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "pkg" / "c1.py").write_text(
            "from pkg.hub import fn_one\n\ndef run1() -> int:\n    return fn_one(1)\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "pkg" / "c2.py").write_text(
            "from pkg.hub import fn_two\n\ndef run2() -> int:\n    return fn_two(2)\n",
            encoding="utf-8",
        )
        self._commit_all("init hub")
        (self.repo / "src" / "pkg" / "hub.py").write_text(
            "def fn_one(x: int) -> int:\n"
            "    return x + 99\n\n"
            "def fn_two(y: int) -> int:\n"
            "    return y + 2\n",
            encoding="utf-8",
        )

        store = StateStore(self.repo)
        svc = FlowService(self.repo, store, GitLabClient())
        res = svc.flow_analyze_impact(
            ["src/pkg/hub.py"],
            include_working_tree=True,
            auto_narrow_from_git=True,
        )
        self.assertIn("src/pkg/c1.py", res["focused_allowed_paths"])
        self.assertNotIn("src/pkg/c2.py", res["focused_allowed_paths"])


if __name__ == "__main__":
    unittest.main()
