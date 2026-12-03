from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from adk_dev_flow.ast_graph import CodeGraph
from adk_dev_flow.cpg import CpgStore
from adk_dev_flow.forge_client import GitLabClient
from adk_dev_flow.mcp_server import FlowService
from adk_dev_flow.models import AtomicTask, SpecContract
from adk_dev_flow.okf import validate_repo
from adk_dev_flow.state_store import StateStore
from adk_dev_flow.workflow import build_dev_workflow, run_pre_critic_review

REPO_ROOT = Path(__file__).resolve().parents[1]


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        [
            "git",
            "-C",
            str(cwd),
            "-c",
            "user.name=Tester",
            "-c",
            "user.email=tester@example.com",
            *args,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


class TestCodeGraphM1Fidelity(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name).resolve()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_relative_imports_and_package_init_connect_blast_radius(self) -> None:
        """Relative imports (from . / ..) and pkg/__init__.py re-exports must connect in CodeGraph."""
        (self.repo / "src" / "pkg" / "sub").mkdir(parents=True)
        (self.repo / "tests").mkdir(parents=True)

        (self.repo / "src" / "pkg" / "core.py").write_text(
            "class CoreService:\n    def run(self) -> int:\n        return 1\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "pkg" / "__init__.py").write_text(
            "from .core import CoreService\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "pkg" / "sub" / "local_util.py").write_text(
            "def ping() -> str:\n    return 'pong'\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "pkg" / "sub" / "helper.py").write_text(
            "from ..core import CoreService\n"
            "from . import local_util\n\n"
            "def use_all() -> str:\n"
            "    svc = CoreService()\n"
            "    svc.run()\n"
            "    return local_util.ping()\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "consumer.py").write_text(
            "from pkg import CoreService\n\n"
            "def consume() -> int:\n"
            "    return CoreService().run()\n",
            encoding="utf-8",
        )

        with CodeGraph(self.repo) as cg:
            rep_core = cg.analyze_impact(["src/pkg/core.py"])
            self.assertIn("src/pkg/__init__.py", rep_core.impacted_production_files)
            self.assertIn("src/pkg/sub/helper.py", rep_core.impacted_production_files)
            self.assertIn("src/consumer.py", rep_core.impacted_production_files)

            rep_local = cg.analyze_impact(["src/pkg/sub/local_util.py"])
            self.assertIn("src/pkg/sub/helper.py", rep_local.impacted_production_files)

    def test_git_snapshot_skeleton_consistency_ignores_dirty_disk_when_synced_from_git(self) -> None:
        """sync_git + get_test_generation_context must return skeletons from the same git snapshot."""
        _git(self.repo, "init", "-b", "main")
        (self.repo / "src").mkdir(parents=True)
        mod_file = self.repo / "src" / "mod.py"
        mod_file.write_text(
            "def committed_fn(a: int) -> int:\n    return a + 1\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", "chore: committed baseline")

        # Overwrite working tree without committing
        mod_file.write_text(
            "def dirty_uncommitted_fn(b: str) -> str:\n    return b\n",
            encoding="utf-8",
        )

        with CodeGraph(self.repo) as cg:
            cg.sync_git()
            ctx = cg.get_test_generation_context(["src/mod.py"])
            skel = ctx["target_skeletons"]["src/mod.py"]
            self.assertIn("committed_fn", skel)
            self.assertNotIn("dirty_uncommitted_fn", skel)

    def test_sync_working_tree_tracks_uncommitted_adds_edits_and_deletions(self) -> None:
        """sync_working_tree overlays dirty/untracked/deleted files cleanly onto the CAS baseline."""
        _git(self.repo, "init", "-b", "main")
        (self.repo / "src").mkdir(parents=True)
        a_file = self.repo / "src" / "a.py"
        a_file.write_text("def old_api() -> int:\n    return 1\n", encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", "chore: initial a")

        # Edit existing file + add brand-new untracked file
        a_file.write_text("def new_api() -> int:\n    return 2\n", encoding="utf-8")
        b_file = self.repo / "src" / "b.py"
        b_file.write_text(
            "from a import new_api\n\ndef call_new() -> int:\n    return new_api()\n",
            encoding="utf-8",
        )

        with CodeGraph(self.repo) as cg:
            cg.sync_working_tree()
            ctx = cg.get_test_generation_context(["src/a.py"])
            self.assertIn("new_api", ctx["target_skeletons"]["src/a.py"])
            self.assertIn("src/b.py", ctx["impact"]["impacted_production_files"])

            # Delete untracked file and re-sync
            b_file.unlink()
            cg.sync_working_tree()
            self.assertNotIn("src/b.py", cg.file_index)

    def test_flow_analyze_impact_closes_cpg_store_connection(self) -> None:
        """FlowService.flow_analyze_impact must close its CodeGraph / CpgStore handle cleanly."""
        _git(self.repo, "init", "-b", "main")
        (self.repo / "src").mkdir(parents=True)
        (self.repo / "src" / "app.py").write_text("def hello() -> str:\n    return 'hi'\n", encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", "init")

        store = StateStore(self.repo)
        svc = FlowService(self.repo, store, GitLabClient())
        close_calls = {"count": 0}
        orig_close = CpgStore.close

        def spy_close(self_store: CpgStore) -> None:
            close_calls["count"] += 1
            orig_close(self_store)

        with patch.object(CpgStore, "close", autospec=True, side_effect=spy_close):
            svc.flow_analyze_impact(["src/app.py"])

        self.assertGreaterEqual(close_calls["count"], 1, "flow_analyze_impact must close CpgStore")


class TestDocCodeGraphM2Consistency(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name).resolve()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_impact_report_surfaces_impacted_okf_docs_via_code_refs_and_paths(self) -> None:
        """CodeGraph.analyze_impact must surface active OKF docs linked via code_refs/paths/body."""
        (self.repo / "src" / "billing").mkdir(parents=True)
        (self.repo / "docs").mkdir(parents=True)
        (self.repo / ".adk" / "knowledge" / "rules").mkdir(parents=True)

        (self.repo / "src" / "billing" / "calc.py").write_text(
            "class InvoiceEngine:\n    def compute(self, x: int) -> int:\n        return x * 2\n",
            encoding="utf-8",
        )
        (self.repo / "docs" / "billing-arch.md").write_text(
            "---\n"
            "type: ArchitectureDoc\n"
            "title: 'Billing Architecture'\n"
            "status: active\n"
            "date: '2026-11-29'\n"
            "code_refs:\n"
            "  - src/billing/calc.py\n"
            "  - InvoiceEngine.compute\n"
            "---\n\n# Billing\nSee `InvoiceEngine.compute`.\n",
            encoding="utf-8",
        )
        (self.repo / "docs" / "old-billing-arch.md").write_text(
            "---\n"
            "type: ArchitectureDoc\n"
            "title: 'Legacy Billing'\n"
            "status: superseded\n"
            "date: '2026-11-20'\n"
            "code_refs:\n"
            "  - src/billing/calc.py\n"
            "---\n\n# Old\n",
            encoding="utf-8",
        )
        (self.repo / ".adk" / "knowledge" / "rules" / "billing.md").write_text(
            "---\n"
            "type: EngineeringRule\n"
            "title: 'Billing Rule'\n"
            "status: active\n"
            "paths:\n"
            "  - src/billing/\n"
            "---\n\nAlways round cleanly.\n",
            encoding="utf-8",
        )

        with CodeGraph(self.repo) as cg:
            rep = cg.analyze_impact(["src/billing/calc.py"])
            self.assertIn("docs/billing-arch.md", rep.impacted_docs)
            self.assertIn(".adk/knowledge/rules/billing.md", rep.impacted_docs)
            self.assertNotIn("docs/old-billing-arch.md", rep.impacted_docs)

    def test_validate_repo_check_code_flags_dead_code_refs_and_renamed_body_symbols(self) -> None:
        """validate_repo(check_code=True) must detect dead code_refs and stale inline symbol/path refs."""
        (self.repo / "src" / "svc").mkdir(parents=True)
        (self.repo / "docs").mkdir(parents=True)
        api_py = self.repo / "src" / "svc" / "api.py"
        api_py.write_text(
            "class AuthClient:\n    def verify_token(self, tok: str) -> bool:\n        return bool(tok)\n",
            encoding="utf-8",
        )
        arch_md = self.repo / "docs" / "arch.md"
        arch_md.write_text(
            "---\n"
            "type: ArchitectureDoc\n"
            "title: 'Auth Arch'\n"
            "status: active\n"
            "date: '2026-11-29'\n"
            "code_refs:\n"
            "  - src/svc/api.py\n"
            "  - AuthClient.verify_token\n"
            "---\n\n# Auth\nUses `src/svc/api.py` and `AuthClient.verify_token`.\n",
            encoding="utf-8",
        )
        (self.repo / "docs" / "retired.md").write_text(
            "---\n"
            "type: ArchitectureDoc\n"
            "title: 'Retired Arch'\n"
            "status: superseded\n"
            "date: '2026-11-01'\n"
            "code_refs:\n"
            "  - src/svc/deleted_module.py\n"
            "---\n\nUses `GhostClass.old_method`.\n",
            encoding="utf-8",
        )

        ok_report = validate_repo(self.repo, check_code=True)
        self.assertTrue(ok_report["valid"], ok_report["errors"])

        # Rename method in Python without updating doc -> must fail check_code!
        api_py.write_text(
            "class AuthClient:\n    def check_token(self, tok: str) -> bool:\n        return bool(tok)\n",
            encoding="utf-8",
        )
        stale_report = validate_repo(self.repo, check_code=True)
        self.assertFalse(stale_report["valid"])
        err_msgs = " ".join(e["message"] for e in stale_report["errors"])
        self.assertIn("AuthClient.verify_token", err_msgs)

        # Also catch stale inline body path when code_refs are removed
        arch_md.write_text(
            "---\n"
            "type: ArchitectureDoc\n"
            "title: 'Auth Arch'\n"
            "status: active\n"
            "date: '2026-11-29'\n"
            "---\n\n# Auth\nSee `src/svc/missing_file.py` and `AuthClient.verify_token`.\n",
            encoding="utf-8",
        )
        body_stale = validate_repo(self.repo, check_code=True)
        self.assertFalse(body_stale["valid"])
        body_msgs = " ".join(e["message"] for e in body_stale["errors"])
        self.assertIn("src/svc/missing_file.py", body_msgs)
        self.assertIn("AuthClient.verify_token", body_msgs)

    def test_real_repository_passes_okf_check_code_consistency(self) -> None:
        """The real repository corpus must pass validate_repo(check_code=True) cleanly."""
        report = validate_repo(REPO_ROOT, check_code=True)
        self.assertTrue(report["valid"], report["errors"])

    def test_self_repo_precise_doc_code_binding(self) -> None:
        """Bare root folder prose tokens like `src/` must not bloat impacted_docs across unrelated modules."""
        with CodeGraph(REPO_ROOT) as cg:
            cg.sync_git()
            mut_rep = cg.analyze_impact(["src/adk_dev_flow/mutation.py"])
            self.assertNotIn("docs/adr/0001-dashboard-webui-channel.md", mut_rep.impacted_docs)

            dash_rep = cg.analyze_impact(["src/adk_dev_flow/dashboard.py"])
            self.assertIn("docs/adr/0001-dashboard-webui-channel.md", dash_rep.impacted_docs)
            self.assertIn("README.md", dash_rep.impacted_docs)

            wf_rep = cg.analyze_impact(["src/adk_dev_flow/workflow.py"])
            self.assertIn("docs/core-data-flow.md", wf_rep.impacted_docs)
            self.assertIn("README.md", wf_rep.impacted_docs)


class TestWorkflowDocSyncClosingGaps(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name).resolve()
        _git(self.repo, "init", "-b", "main")
        (self.repo / "src" / "engine").mkdir(parents=True)
        (self.repo / "docs").mkdir(parents=True)
        (self.repo / "tests").mkdir(parents=True)
        (self.repo / "src" / "__init__.py").write_text("", encoding="utf-8")
        (self.repo / "src" / "engine" / "__init__.py").write_text("", encoding="utf-8")
        (self.repo / "src" / "engine" / "core.py").write_text(
            "class Engine:\n    def run(self, x: int) -> int:\n        return 0\n",
            encoding="utf-8",
        )
        (self.repo / "docs" / "engine-arch.md").write_text(
            "---\n"
            "type: ArchitectureDoc\n"
            "title: 'Engine Architecture'\n"
            "status: active\n"
            "date: '2026-11-29'\n"
            "code_refs:\n"
            "  - src/engine/core.py\n"
            "  - Engine.run\n"
            "---\n\n# Engine\nUses `Engine.run`.\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", "chore: baseline engine with active arch doc")
        self.store = StateStore(self.repo)
        self.forge = GitLabClient()
        self.service = FlowService(self.repo, self.store, self.forge)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    async def test_flow_lock_spec_requires_doc_sync_note_or_allowed_doc_path_when_impacted_docs_exist(self) -> None:
        """flow_lock_spec must require either doc_sync_note or impacted doc in allowed_paths."""
        run_id = (await self.service.flow_init("Engine feature"))["run_id"]
        spec = SpecContract(
            title="Implement engine math",
            summary="Return x * 2",
            design_doc="Compute double in Engine.run.",
            allowed_paths=["src/engine/"],
            acceptance_test_path="tests/test_engine.py",
            acceptance_test_code="from src.engine.core import Engine\ndef test_run():\n    assert Engine().run(3) == 6\n",
            require_tdd_red=True,
            require_mutation_gate=False,
            tasks=[AtomicTask(id="T1", title="Engine", description="Double x", target_files=["src/engine/core.py"])],
        )
        with patch.dict(os.environ, {"ADK_WORKER_PROVIDER": "mock"}, clear=False):
            imp = self.service.flow_analyze_impact(["src/engine/core.py"], run_id=run_id)
            self.assertIn("docs/engine-arch.md", imp["impacted_docs"])
            self.service.flow_preflight_test(spec.acceptance_test_path, spec.acceptance_test_code, run_id=run_id)
            pc = await self.service.flow_pre_critic(run_id=run_id, spec=spec)
            self.assertTrue(pc["approved"])

            # Locking without doc_sync_note and without doc in allowed_paths must fail!
            blocked = self.service.flow_lock_spec(run_id, spec)
            self.assertIn("error", blocked)
            self.assertIn("docs/engine-arch.md", blocked["error"])

            # Providing doc_sync_note (and re-running Pre-Critic since spec changed) unlocks cleanly!
            spec_with_note = spec.model_copy(
                update={"doc_sync_note": "仅补全内部实现逻辑，Engine.run 公共契约与架构不变"}
            )
            pc2 = await self.service.flow_pre_critic(run_id=run_id, spec=spec_with_note)
            self.assertTrue(pc2["approved"])
            locked = self.service.flow_lock_spec(run_id, spec_with_note)
            self.assertEqual(locked.get("status"), "SPEC_LOCKED")

    async def test_step3_prompt_receives_docs_from_skeleton_shaped_impact(self) -> None:
        """flow_analyze_impact(include_skeletons=True) nests impacted_docs under "impact".

        The dedicated impacted-docs line of the Pre-Critic prompt must list them for that shape too,
        not only for the flat analyze_impact() report.
        """
        captured_prompts: list[str] = []

        async def fake_generate(self_llm, req, stream=False):
            from google.adk.models.llm_response import LlmResponse
            from google.genai import types

            captured_prompts.append(req.contents[0].parts[0].text)
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part(text='{"approved": true, "consistency_score": 1.0, "summary": "ok"}')],
                )
            )

        run_id = (await self.service.flow_init("Engine feature"))["run_id"]
        nested = self.service.flow_analyze_impact(
            ["src/engine/core.py"], include_skeletons=True, run_id=run_id
        )
        self.assertIn("impact", nested, "skeleton-shaped payload is nested by construction")
        self.assertIn("docs/engine-arch.md", nested["impacted_docs"])
        self.assertIn("docs/engine-arch.md", nested["impact"]["impacted_docs"])
        nested_only = {"impact": nested["impact"], "target_skeletons": nested["target_skeletons"]}
        spec = SpecContract(
            title="Implement engine math",
            summary="Return x * 2",
            design_doc="Compute double in Engine.run.",
            allowed_paths=["src/engine/"],
            acceptance_test_path="tests/test_engine.py",
            acceptance_test_code="from src.engine.core import Engine\ndef test_run():\n    assert Engine().run(3) == 6\n",
            require_tdd_red=True,
            require_mutation_gate=False,
            tasks=[AtomicTask(id="T1", title="Engine", description="Double x", target_files=["src/engine/core.py"])],
        )
        with patch.dict(os.environ, {"ADK_WORKER_PROVIDER": ""}, clear=False):
            with patch("adk_dev_flow.codebuddy_bridge.CodeBuddyLlm.generate_content_async", new=fake_generate):
                res = await run_pre_critic_review(spec, run_id="r-docs-nested", impact_analysis=nested_only)

        self.assertTrue(res["approved"])
        docs_lines = [
            line for line in captured_prompts[0].splitlines() if line.startswith("- 受影响 OKF/架构文档")
        ]
        self.assertEqual(len(docs_lines), 1)
        self.assertIn("docs/engine-arch.md", docs_lines[0])
        self.assertNotIn("无直接关联文档", docs_lines[0])

    def test_validate_code_doc_consistency_catches_broken_markdown_links(self) -> None:
        """Relative Markdown links [label](path) inside active OKF docs must point to existing files."""
        (self.repo / "docs" / "guide.md").write_text(
            "---\n"
            "type: OpsGuide\n"
            "title: 'Guide'\n"
            "status: active\n"
            "date: '2026-11-29'\n"
            "---\n\n"
            "See [Valid](engine-arch.md) and [Broken](missing_doc.md#section) and [Ext](https://example.com).\n",
            encoding="utf-8",
        )
        report = validate_repo(self.repo, check_code=True)
        self.assertFalse(report["valid"])
        err_text = " ".join(e["message"] for e in report["errors"])
        self.assertIn("missing_doc.md", err_text)
        self.assertNotIn("engine-arch.md", err_text)

    async def test_step8_publish_mr_catches_invalid_okf_adr_symmetry(self) -> None:
        """Step 8 publish_mr_node must veto broken OKF doc schema or ADR symmetry errors too."""
        run_id = "okf-adr-veto-01"
        self.store.create_run(run_id, issue_iid=88)
        spec = SpecContract(
            issue_iid=88,
            title="Add ADR with broken supersedes backlink",
            summary="Update docs cleanly",
            allowed_paths=["docs/"],
            acceptance_test_path="tests/test_doc.py",
            acceptance_test_code="def test_doc():\n    assert True\n",
            require_tdd_red=False,
            require_mutation_gate=False,
            tasks=[AtomicTask(id="T1", title="ADR", description="Add ADR", target_files=["docs/adr/0002-new.md"])],
        )
        self.store.update_run(run_id, status="SPEC_LOCKED", spec_json=spec.model_dump_json())

        wf = build_dev_workflow(self.repo, self.store, self.forge, run_id=run_id)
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
        prep_out = await prep_node(json.dumps({"spec": spec.model_dump()}))

        wt = Path(prep_out["worktree"])
        (wt / "docs" / "adr").mkdir(parents=True, exist_ok=True)
        (wt / "docs" / "adr" / "0001-old.md").write_text(
            "---\ntype: ADR\nadr: 1\ntitle: 'Old'\nstatus: accepted\ndate: '2026-11-01'\n---\n\n# Old\n",
            encoding="utf-8",
        )
        (wt / "docs" / "adr" / "0002-new.md").write_text(
            "---\ntype: ADR\nadr: 2\ntitle: 'New'\nstatus: accepted\ndate: '2026-11-29'\nsupersedes: [1]\n---\n\n# New\n",
            encoding="utf-8",
        )
        _git(wt, "add", "docs/adr")
        _git(wt, "commit", "-m", "docs(adr): add broken symmetry")
        self.store.update_run(run_id, status="VERIFYING")

        res = await publish_node(prep_out)
        self.assertEqual(res["status"], "ESCALATED")
        self.assertIn("对称性破坏", str(res.get("reason") or res.get("error") or ""))

    def test_enforcement_pre_commit_checks_code_doc_consistency_when_enabled(self) -> None:
        """L2 enforcement.main() blocks commit when ADK_CHECK_CODE_ON_COMMIT=1 and doc refs broke."""
        from adk_dev_flow.enforcement import DENY_EXIT_CODE, main as enforcement_main

        # Break docs/engine-arch.md by renaming Engine.run in src/engine/core.py
        (self.repo / "src" / "engine" / "core.py").write_text(
            "class Engine:\n    def execute(self, x: int) -> int:\n        return x\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", "src/engine/core.py")

        old_cwd = Path.cwd()
        try:
            os.chdir(self.repo)
            with patch.dict(os.environ, {"ADK_CHECK_CODE_ON_COMMIT": "1"}, clear=False):
                rc = enforcement_main([])
            self.assertEqual(rc, DENY_EXIT_CODE)

            with patch.dict(
                os.environ,
                {"ADK_CHECK_CODE_ON_COMMIT": "1", "ADK_FLOW_ENFORCE": "off"},
                clear=False,
            ):
                rc_bypass = enforcement_main([])
            self.assertEqual(rc_bypass, 0)
        finally:
            os.chdir(old_cwd)


class TestPipelineDocConsistencyM3(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name).resolve()
        _git(self.repo, "init", "-b", "main")
        (self.repo / "src" / "calc").mkdir(parents=True)
        (self.repo / "docs").mkdir(parents=True)
        (self.repo / "tests").mkdir(parents=True)
        (self.repo / "src" / "__init__.py").write_text("", encoding="utf-8")
        (self.repo / "src" / "calc" / "__init__.py").write_text("", encoding="utf-8")
        (self.repo / "src" / "calc" / "engine.py").write_text(
            "class TaxEngine:\n"
            "    def _compute_rate(self, x: int) -> int:\n"
            "        return x\n\n"
            "    def run(self, x: int) -> int:\n"
            "        return self._compute_rate(x)\n",
            encoding="utf-8",
        )
        (self.repo / "docs" / "tax-arch.md").write_text(
            "---\n"
            "type: ArchitectureDoc\n"
            "title: 'Tax Engine Architecture'\n"
            "status: active\n"
            "date: '2026-11-29'\n"
            "code_refs:\n"
            "  - src/calc/engine.py\n"
            "  - TaxEngine._compute_rate\n"
            "---\n\n# Tax\nUses `TaxEngine._compute_rate`.\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", "chore: baseline with active architecture doc")
        self.store = StateStore(self.repo)
        self.forge = GitLabClient()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    async def test_step8_publish_mr_blocks_when_code_change_breaks_active_doc_code_refs(self) -> None:
        """Step 8 publish_mr_node must veto (ESCALATED) if code changes break an active OKF doc's code_refs."""
        run_id = "doc-veto-01"
        self.store.create_run(run_id, issue_iid=77)
        spec = SpecContract(
            issue_iid=77,
            title="Refactor internal rate helper",
            summary="Rename _compute_rate without updating doc",
            allowed_paths=["src/calc/"],
            acceptance_test_path="tests/test_tax.py",
            acceptance_test_code="def test_tax():\n    assert True\n",
            require_tdd_red=False,
            require_mutation_gate=False,
            tasks=[AtomicTask(id="T1", title="Refactor", description="Rename helper", target_files=["src/calc/engine.py"])],
        )
        self.store.update_run(run_id, status="SPEC_LOCKED", spec_json=spec.model_dump_json())

        wf = build_dev_workflow(self.repo, self.store, self.forge, run_id=run_id)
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
        prep_out = await prep_node(json.dumps({"spec": spec.model_dump()}))

        wt = Path(prep_out["worktree"])
        # Rename private helper _compute_rate -> _calc_rate (audit_ast_diff ignores _ methods,
        # so ONLY CodeGraph <-> OKF consistency gate catches that docs/tax-arch.md broke!)
        (wt / "src" / "calc" / "engine.py").write_text(
            "class TaxEngine:\n"
            "    def _calc_rate(self, x: int) -> int:\n"
            "        return x * 2\n\n"
            "    def run(self, x: int) -> int:\n"
            "        return self._calc_rate(x)\n",
            encoding="utf-8",
        )
        _git(wt, "add", "src/calc/engine.py")
        _git(wt, "commit", "-m", "refactor: rename _compute_rate to _calc_rate")
        self.store.update_run(run_id, status="VERIFYING")

        res = await publish_node(prep_out)
        self.assertEqual(res["status"], "ESCALATED")
        self.assertIn("TaxEngine._compute_rate", str(res.get("reason") or res.get("error") or ""))

    async def test_step3_pre_critic_prompt_receives_impacted_docs(self) -> None:
        """run_pre_critic_review must pass impacted_docs into the Pre-Critic prompt."""
        captured_prompts: list[str] = []

        async def fake_generate(self_llm, req, stream=False):
            from google.adk.models.llm_response import LlmResponse
            from google.genai import types

            captured_prompts.append(req.contents[0].parts[0].text)
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part(text='{"approved": true, "consistency_score": 1.0, "summary": "ok"}')],
                )
            )

        spec = SpecContract(
            title="Update engine",
            summary="Update rate logic",
            design_doc="Change internal rate calculation.",
            allowed_paths=["src/calc/"],
            acceptance_test_path="tests/test_tax.py",
            acceptance_test_code="def test_tax():\n    assert False\n",
            require_tdd_red=True,
            require_mutation_gate=False,
            tasks=[AtomicTask(id="T1", title="Update", description="Update", target_files=["src/calc/engine.py"])],
        )
        impact = {
            "impacted_production_files": ["src/calc/engine.py"],
            "impacted_test_files": [],
            "impacted_docs": ["docs/tax-arch.md"],
        }
        with patch.dict(os.environ, {"ADK_WORKER_PROVIDER": ""}, clear=False):
            with patch("adk_dev_flow.codebuddy_bridge.CodeBuddyLlm.generate_content_async", new=fake_generate):
                res = await run_pre_critic_review(spec, run_id="r-docs-1", impact_analysis=impact)

        self.assertTrue(res["approved"])
        self.assertEqual(len(captured_prompts), 1)
        self.assertIn("docs/tax-arch.md", captured_prompts[0])


if __name__ == "__main__":
    unittest.main()
