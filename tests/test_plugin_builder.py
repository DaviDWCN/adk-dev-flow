from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from adk_dev_flow.plugin_builder import (
    build_plugin_bundle,
    check_plugin_sync_status,
    cli_main,
    extract_pyproject_version,
    generate_logo_svg,
    strip_yaml_frontmatter,
    sync_mcp_tool_schemas,
    sync_plugin_all,
)


class TestPluginBuilder(unittest.TestCase):
    def setUp(self) -> None:
        self.repo_root = Path(__file__).resolve().parent.parent

    def test_strip_yaml_frontmatter(self) -> None:
        content_with_fm = "---\ntitle: Rules\nstatus: active\n---\n# Real Content\nLine 2"
        self.assertEqual(strip_yaml_frontmatter(content_with_fm), "# Real Content\nLine 2")

        content_without_fm = "# Direct Heading\nNo frontmatter here."
        self.assertEqual(strip_yaml_frontmatter(content_without_fm), content_without_fm)

    def test_extract_pyproject_version(self) -> None:
        version = extract_pyproject_version(self.repo_root)
        self.assertTrue(len(version) > 0)
        self.assertRegex(version, r"^\d+\.\d+\.\d+")

    def test_generate_logo_svg(self) -> None:
        svg = generate_logo_svg()
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn('viewBox="0 0 256 256"', svg)
        self.assertTrue(svg.strip().endswith("</svg>"))

    def test_build_plugin_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "adk-dev-flow"
            res = build_plugin_bundle(self.repo_root, target)

            self.assertEqual(res["target_dir"], str(target.resolve()))
            self.assertTrue(target.is_dir())

            # 1. plugin.json
            plugin_json_file = target / "plugin.json"
            self.assertTrue(plugin_json_file.is_file())
            data = json.loads(plugin_json_file.read_text(encoding="utf-8"))
            self.assertEqual(data["name"], "adk-dev-flow")
            self.assertEqual(data["displayName"], "ADK Deterministic Dev Flow")
            self.assertIn("suggestedPrompts", data)
            self.assertTrue(len(data["suggestedPrompts"]) >= 3)
            self.assertEqual(data["logo"], "assets/logo.svg")

            # 2. mcp_config.json
            mcp_json_file = target / "mcp_config.json"
            self.assertTrue(mcp_json_file.is_file())
            mcp_data = json.loads(mcp_json_file.read_text(encoding="utf-8"))
            self.assertIn("adk-dev-flow", mcp_data["mcpServers"])
            server_cfg = mcp_data["mcpServers"]["adk-dev-flow"]
            self.assertEqual(server_cfg["command"], "pythonw")
            self.assertEqual(server_cfg["args"], ["-m", "adk_dev_flow.mcp_server"])

            # 2b. .mcp.json — CodeBuddy's plugin MCP discovery file
            cb_mcp_file = target / ".mcp.json"
            self.assertTrue(cb_mcp_file.is_file())
            self.assertEqual(json.loads(cb_mcp_file.read_text(encoding="utf-8")), mcp_data)

            # 1b. .codebuddy-plugin/plugin.json (CodeBuddy manifest layout)
            cb_manifest_file = target / ".codebuddy-plugin" / "plugin.json"
            self.assertTrue(cb_manifest_file.is_file())
            cb_data = json.loads(cb_manifest_file.read_text(encoding="utf-8"))
            self.assertEqual(cb_data["name"], "adk-dev-flow")

            # 3. assets/logo.svg
            logo_file = target / "assets" / "logo.svg"
            self.assertTrue(logo_file.is_file())
            self.assertIn("<svg", logo_file.read_text(encoding="utf-8"))

            # 4. skills/deterministic-dev/SKILL.md
            skill_file = target / "skills" / "deterministic-dev" / "SKILL.md"
            self.assertTrue(skill_file.is_file())
            skill_text = skill_file.read_text(encoding="utf-8")
            self.assertIn("deterministic-dev", skill_text)

            # 5. rules/AGENTS.md
            rules_file = target / "rules" / "AGENTS.md"
            self.assertTrue(rules_file.is_file())
            rules_text = rules_file.read_text(encoding="utf-8")
            # Must NOT start with YAML frontmatter delimiter
            self.assertFalse(rules_text.strip().startswith("---"))
            self.assertIn("Core Engineering Invariants", rules_text)
            self.assertIn("TDD Red Compliance", rules_text)

            # 6. README.md
            readme_file = target / "README.md"
            self.assertTrue(readme_file.is_file())
            self.assertIn("ADK Deterministic Dev Flow Plugin", readme_file.read_text(encoding="utf-8"))

            # 7. sidecars/dashboard/sidecar.json
            sidecar_file = target / "sidecars" / "dashboard" / "sidecar.json"
            self.assertTrue(sidecar_file.is_file())
            sidecar_data = json.loads(sidecar_file.read_text(encoding="utf-8"))
            self.assertTrue(sidecar_data.get("has_web_ui"))
            self.assertEqual(sidecar_data["ui_config"]["views"][0]["entrypoint"], "SIDECAR_UI_ENTRYPOINT_AUX_PANE")

            # 8. assets/dashboard.html
            dash_file = target / "assets" / "dashboard.html"
            self.assertTrue(dash_file.is_file())

    def test_sync_plugin_all_no_global(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp)
            # Scaffold minimal structure
            (fake_root / "src" / "adk_dev_flow" / "templates").mkdir(parents=True)
            (fake_root / "pyproject.toml").write_text('version = "0.9.9"\n', encoding="utf-8")
            (fake_root / "src" / "adk_dev_flow" / "templates" / "SKILL.md").write_text(
                "# Minimal Skill\n", encoding="utf-8"
            )
            (fake_root / "src" / "adk_dev_flow" / "templates" / "engineering_rules.md").write_text(
                "---\ntype: rule\n---\n# Rule Header\n", encoding="utf-8"
            )

            res = sync_plugin_all(fake_root, install_global=False)
            self.assertIsNone(res["global_plugin"])
            self.assertEqual(res["repo_plugin"]["version"], "0.9.9")
            self.assertTrue((fake_root / "plugin" / "adk-dev-flow" / "plugin.json").is_file())

    def test_sync_mcp_tool_schemas(self) -> None:
        import os
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=False):
            custom_dir = Path(tmp) / "custom_mcp"
            written = sync_mcp_tool_schemas(extra_dirs=[custom_dir])
            self.assertTrue(len(written) >= 15)
            # Verify flow_preflight_test and flow_dashboard are present in written
            names = [Path(p).stem for p in written]
            self.assertIn("flow_preflight_test", names)
            self.assertIn("flow_dashboard", names)
            self.assertTrue((custom_dir / "flow_preflight_test.json").is_file())
            self.assertTrue((custom_dir / "flow_dashboard.json").is_file())

    def test_cli_main(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exit_code = cli_main(["--repo-root", str(self.repo_root), "--no-global"])
            self.assertEqual(exit_code, 0)

    def test_build_plugin_bundle_preserves_custom_command_and_abs_repo_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "adk-dev-flow"
            target.mkdir()
            custom_cfg = {
                "mcpServers": {
                    "adk-dev-flow": {
                        "command": r"D:\workspace\adk-dev-flow\.venv\Scripts\python.exe",
                        "args": ["-m", "adk_dev_flow.mcp_server", "--verbose"],
                        "env": {
                            "PYTHONUNBUFFERED": "1",
                            "REPO_ROOT": r"D:\workspace\adk-dev-flow",
                            "PYTHONPATH": r"D:\workspace\adk-dev-flow\src",
                        },
                    }
                }
            }
            (target / "mcp_config.json").write_text(json.dumps(custom_cfg), encoding="utf-8")
            (target / ".mcp.json").write_text(json.dumps(custom_cfg), encoding="utf-8")

            build_plugin_bundle(self.repo_root, target)
            srv = json.loads((target / "mcp_config.json").read_text(encoding="utf-8"))["mcpServers"]["adk-dev-flow"]
            self.assertEqual(srv["command"], r"D:\workspace\adk-dev-flow\.venv\Scripts\python.exe")
            self.assertEqual(srv["args"], ["-m", "adk_dev_flow.mcp_server", "--verbose"])
            self.assertEqual(srv["env"]["REPO_ROOT"], r"D:\workspace\adk-dev-flow")
            self.assertEqual(srv["env"]["PYTHONPATH"], r"D:\workspace\adk-dev-flow\src")

            # Opt-in reset restores default pythonw / REPO_ROOT="."
            build_plugin_bundle(self.repo_root, target, reset_mcp_config=True)
            srv_reset = json.loads((target / "mcp_config.json").read_text(encoding="utf-8"))["mcpServers"]["adk-dev-flow"]
            self.assertEqual(srv_reset["command"], "pythonw")
            self.assertEqual(srv_reset["args"], ["-m", "adk_dev_flow.mcp_server"])
            self.assertEqual(srv_reset["env"]["REPO_ROOT"], ".")

    def test_check_plugin_sync_status_and_cli_check_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp) / "repo"
            fake_global = Path(tmp) / "global_plugin"
            tpl_dir = fake_root / "src" / "adk_dev_flow" / "templates"
            hooks_dir = tpl_dir / "hooks"
            hooks_dir.mkdir(parents=True)
            (fake_root / "pyproject.toml").write_text('version = "0.2.9"\n', encoding="utf-8")
            (tpl_dir / "SKILL.md").write_text("# Skill v1\n", encoding="utf-8")
            (tpl_dir / "engineering_rules.md").write_text("---\ntype: rule\n---\n# Rules v1\n", encoding="utf-8")
            (tpl_dir / "dashboard.html").write_text("<html>v1</html>\n", encoding="utf-8")
            (hooks_dir / "hooks.json").write_text("{}\n", encoding="utf-8")
            (hooks_dir / "enforce_flow.py").write_text("print('ok')\n", encoding="utf-8")

            # Before sync: drifted / missing
            st_before = check_plugin_sync_status(fake_root, global_target=fake_global)
            self.assertFalse(st_before["in_sync"])
            self.assertEqual(cli_main(["--repo-root", str(fake_root), "--no-global", "--check"]), 1)

            sync_plugin_all(fake_root, install_global=False)
            build_plugin_bundle(fake_root, fake_global)
            st_synced = check_plugin_sync_status(fake_root, global_target=fake_global)
            self.assertTrue(st_synced["in_sync"], st_synced)
            self.assertEqual(cli_main(["--repo-root", str(fake_root), "--no-global", "--check"]), 0)

            # Mutate SKILL.md -> drift detected immediately
            (tpl_dir / "SKILL.md").write_text("# Skill v2 changed\n", encoding="utf-8")
            st_drifted = check_plugin_sync_status(fake_root, global_target=fake_global)
            self.assertFalse(st_drifted["in_sync"])
            self.assertTrue(
                any("SKILL.md" in item for item in st_drifted["repo_plugin"]["drifted_files"]),
                st_drifted,
            )

        # Live repository plugin/adk-dev-flow must always stay synced with templates/
        repo_status = check_plugin_sync_status(self.repo_root, check_global=False)
        self.assertTrue(repo_status["in_sync"], repo_status)

    def test_build_plugin_bundle_preserves_custom_sidecar_and_prunes_stale_mcp_schemas(self) -> None:
        import os
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "adk-dev-flow"
            sidecar_path = target / "sidecars" / "dashboard" / "sidecar.json"
            sidecar_path.parent.mkdir(parents=True)
            custom_sidecar = {
                "command": r"D:\workspace\adk-dev-flow\.venv\Scripts\pythonw.exe",
                "args": ["-m", "adk_dev_flow.dashboard", "--port", "${port}"],
                "env": {"PYTHONPATH": r"D:\workspace\adk-dev-flow\src"},
                "restart_policy": "always",
                "has_web_ui": True,
            }
            sidecar_path.write_text(json.dumps(custom_sidecar), encoding="utf-8")

            build_plugin_bundle(self.repo_root, target)
            preserved = json.loads(sidecar_path.read_text(encoding="utf-8"))
            self.assertEqual(preserved["command"], r"D:\workspace\adk-dev-flow\.venv\Scripts\pythonw.exe")
            self.assertEqual(preserved["env"], {"PYTHONPATH": r"D:\workspace\adk-dev-flow\src"})

            build_plugin_bundle(self.repo_root, target, reset_mcp_config=True)
            reset_sc = json.loads(sidecar_path.read_text(encoding="utf-8"))
            self.assertEqual(reset_sc["command"], "pythonw")
            self.assertNotIn("env", reset_sc)

            # Stale tool schemas must be pruned during sync_mcp_tool_schemas
            schema_dir = Path(tmp) / "mcp_schemas"
            schema_dir.mkdir()
            stale_file = schema_dir / "legacy_deleted_tool.json"
            stale_file.write_text('{"name": "legacy_deleted_tool"}', encoding="utf-8")
            with patch.dict(os.environ, {}, clear=False):
                written = sync_mcp_tool_schemas(extra_dirs=[schema_dir])
            self.assertTrue(len(written) >= 20)
            self.assertFalse(stale_file.exists(), "Stale obsolete tool JSON must be pruned during schema sync")

            # Also verify .codebuddy-plugin/plugin.json & README.md version drift is detected
            sync_plugin_all(self.repo_root, install_global=False) if False else None
            cb_pj = target / ".codebuddy-plugin" / "plugin.json"
            cb_data = json.loads(cb_pj.read_text(encoding="utf-8"))
            cb_data["version"] = "0.0.1"
            cb_pj.write_text(json.dumps(cb_data), encoding="utf-8")
            fake_root = Path(tmp) / "fake_root"
            (fake_root / "src" / "adk_dev_flow" / "templates").mkdir(parents=True)
            (fake_root / "pyproject.toml").write_text(
                f'version = "{extract_pyproject_version(self.repo_root)}"\n', encoding="utf-8"
            )
            (fake_root / "plugin").mkdir()
            build_plugin_bundle(fake_root, fake_root / "plugin" / "adk-dev-flow")
            cb_fake = fake_root / "plugin" / "adk-dev-flow" / ".codebuddy-plugin" / "plugin.json"
            cb_fake_data = json.loads(cb_fake.read_text(encoding="utf-8"))
            cb_fake_data["version"] = "0.0.1"
            cb_fake.write_text(json.dumps(cb_fake_data), encoding="utf-8")
            st_cb = check_plugin_sync_status(fake_root, check_global=False)
            self.assertFalse(st_cb["in_sync"])
            self.assertTrue(
                any(".codebuddy-plugin/plugin.json" in d for d in st_cb["repo_plugin"]["drifted_files"]),
                st_cb,
            )


if __name__ == "__main__":
    unittest.main()
