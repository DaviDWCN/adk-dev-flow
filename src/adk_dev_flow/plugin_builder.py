from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any


def get_default_gemini_plugins_dir() -> Path:
    """Resolve global ~/.gemini/config/plugins path across platforms."""
    user_home = Path.home()
    return user_home / ".gemini" / "config" / "plugins"


def get_codebuddy_marketplace_manifest_path(repo_root: Path) -> Path:
    """Path of the local CodeBuddy marketplace manifest inside the repo."""
    return repo_root.resolve() / ".codebuddy-plugin" / "marketplace.json"


def write_codebuddy_marketplace_manifest(repo_root: Path, version: str) -> Path:
    """Emit a local CodeBuddy marketplace manifest so `codebuddy plugin` can discover adk-dev-flow.

    Mirrors the manifest format used by agent-harness-main:
    .codebuddy-plugin/marketplace.json declaring the plugin bundle at ./plugin/adk-dev-flow.
    """
    root = repo_root.resolve()
    manifest_path = get_codebuddy_marketplace_manifest_path(root)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)

    manifest = {
        "name": "adk-dev-flow-local",
        "owner": {
            "name": "David"
        },
        "description": "Local marketplace for the ADK Deterministic Dev Flow plugin",
        "plugins": [
            {
                "name": "adk-dev-flow",
                "source": "./plugin/adk-dev-flow",
                "description": "面向 Python 业务仓库的确定性 AI 研发工作流系统：FastMCP 22 工具、AST 代码图谱影响面分析、隔离 TDD 红灯预检与 Step 3 前置 Critic、Git Worktree 隔离施工、像素工坊实时看板与 AST/DFG 确定性硬门禁。",
                "version": version,
            }
        ],
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest_path


def generate_logo_svg() -> str:
    """Generate a clean, modern SVG logo for adk-dev-flow plugin."""
    return """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" width="256" height="256">
  <defs>
    <linearGradient id="bgGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#0f172a"/>
      <stop offset="50%" stop-color="#1e293b"/>
      <stop offset="100%" stop-color="#090d16"/>
    </linearGradient>
    <linearGradient id="accentGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#38bdf8"/>
      <stop offset="100%" stop-color="#2563eb"/>
    </linearGradient>
    <linearGradient id="goldGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#fcd34d"/>
      <stop offset="100%" stop-color="#f59e0b"/>
    </linearGradient>
    <filter id="glow" x="-20%" y="-20%" width="140%" height="140%">
      <feGaussianBlur stdDeviation="4" result="blur" />
      <feComposite in="SourceGraphic" in2="blur" operator="over" />
    </filter>
  </defs>

  <!-- Background Base -->
  <rect width="256" height="256" rx="48" fill="url(#bgGrad)" stroke="#334155" stroke-width="4"/>

  <!-- Pipeline Network Track -->
  <path d="M 48 80 L 128 48 L 208 80 L 208 176 L 128 208 L 48 176 Z" 
        fill="none" stroke="#1e3a8a" stroke-width="8" stroke-dasharray="8 8" opacity="0.6"/>

  <!-- Central Shield / Workstation Badge -->
  <path d="M 128 54 L 196 86 L 196 150 C 196 182 166 206 128 218 C 90 206 60 182 60 150 L 60 86 Z" 
        fill="#0f172a" stroke="url(#accentGrad)" stroke-width="5" filter="url(#glow)"/>

  <!-- Code / AST Graph Nodes inside Shield -->
  <circle cx="128" cy="94" r="10" fill="url(#goldGrad)" />
  <circle cx="94" cy="142" r="8" fill="#38bdf8" />
  <circle cx="162" cy="142" r="8" fill="#38bdf8" />
  <circle cx="128" cy="176" r="9" fill="#10b981" />

  <!-- Connection Edges -->
  <line x1="128" y1="94" x2="94" y2="142" stroke="#64748b" stroke-width="3" />
  <line x1="128" y1="94" x2="162" y2="142" stroke="#64748b" stroke-width="3" />
  <line x1="94" y1="142" x2="128" y2="176" stroke="#64748b" stroke-width="3" />
  <line x1="162" y1="142" x2="128" y2="176" stroke="#64748b" stroke-width="3" />

  <!-- Pixel Gear Center -->
  <rect x="123" y="127" width="10" height="10" fill="#e2e8f0" rx="2"/>
  <rect x="120" y="130" width="16" height="4" fill="#e2e8f0"/>
  <rect x="126" y="124" width="4" height="16" fill="#e2e8f0"/>

  <!-- Terminal Bracket Indicators -->
  <path d="M 78 120 L 70 132 L 78 144" fill="none" stroke="#fcd34d" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
  <path d="M 178 120 L 186 132 L 178 144" fill="none" stroke="#fcd34d" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
</svg>
"""


def strip_yaml_frontmatter(content: str) -> str:
    """Remove YAML frontmatter (--- ... ---) from Markdown documents for rules/AGENTS.md."""
    stripped = content.strip()
    if stripped.startswith("---"):
        parts = stripped.split("---", 2)
        if len(parts) >= 3:
            return parts[2].strip()
    return stripped


def extract_pyproject_version(repo_root: Path) -> str:
    """Extract version string from pyproject.toml."""
    pyproject_path = repo_root / "pyproject.toml"
    if pyproject_path.exists():
        text = pyproject_path.read_text(encoding="utf-8")
        match = re.search(r'version\s*=\s*["\']([^"\']+)["\']', text)
        if match:
            return match.group(1)
    return "0.2.0"


def build_plugin_bundle(
    repo_root: Path,
    target_dir: Path,
    *,
    reset_mcp_config: bool = False,
) -> dict[str, Any]:
    """Generate or update the full plugin bundle in the specified directory."""
    root = repo_root.resolve()
    target = target_dir.resolve()
    target.mkdir(parents=True, exist_ok=True)

    version = extract_pyproject_version(root)

    # 1. plugin.json
    plugin_json_data = {
        "name": "adk-dev-flow",
        "displayName": "ADK Deterministic Dev Flow",
        "version": version,
        "description": "面向 Python 业务仓库的确定性 AI 研发工作流系统：FastMCP 22 工具、AST 代码图谱影响面分析、隔离 TDD 红灯预检与 Step 3 前置 Critic、Git Worktree 隔离施工、像素工坊实时看板与 AST/DFG 确定性硬门禁。",
        "logo": "assets/logo.svg",
        "suggestedPrompts": [
          "按照确定性研发流程处理当前的开发需求",
          "使用 AST 代码图谱分析目标代码的影响面与爆炸半径",
          "打开当前任务的 ADK 像素工坊工位动画看板"
        ],
        "author": {
            "name": "David",
            "email": "david@example.com"
        },
        "homepage": "https://github.com/DaviDWCN/adk-dev-flow",
        "repository": "https://github.com/DaviDWCN/adk-dev-flow.git",
        "license": "MIT",
        "keywords": [
            "adk",
            "mcp",
            "workflow",
            "tdd",
            "ast",
            "code-graph",
            "sandbox",
            "codebuddy",
            "antigravity"
        ]
    }
    (target / "plugin.json").write_text(
        json.dumps(plugin_json_data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # 1b. .codebuddy-plugin/plugin.json — CodeBuddy expects the manifest under
    #     the .codebuddy-plugin/ subdirectory (mirrors agent-harness layout).
    cb_manifest_dir = target / ".codebuddy-plugin"
    cb_manifest_dir.mkdir(parents=True, exist_ok=True)
    (cb_manifest_dir / "plugin.json").write_text(
        json.dumps(plugin_json_data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # 2. mcp_config.json & .mcp.json
    # Preserve existing user-defined command, args, and environment variables
    # (such as custom .venv python.exe, absolute REPO_ROOT, PYTHONPATH, or tokens)
    # unless reset_mcp_config=True is explicitly requested.
    existing_command = ""
    existing_args: list[str] | None = None
    existing_env: dict[str, str] = {}
    if not reset_mcp_config:
        for existing_file in (target / "mcp_config.json", target / ".mcp.json"):
            if not existing_file.is_file():
                continue
            try:
                prev_data = json.loads(existing_file.read_text(encoding="utf-8"))
                prev_srv = prev_data.get("mcpServers", {}).get("adk-dev-flow", {})
                if isinstance(prev_srv, dict):
                    cmd_val = prev_srv.get("command")
                    if isinstance(cmd_val, str) and cmd_val.strip() and not existing_command:
                        existing_command = cmd_val.strip()
                    args_val = prev_srv.get("args")
                    if isinstance(args_val, list) and args_val and existing_args is None:
                        existing_args = [str(a) for a in args_val]
                    prev_env = prev_srv.get("env", {})
                    if isinstance(prev_env, dict):
                        existing_env.update({str(k): str(v) for k, v in prev_env.items()})
            except Exception:
                pass

    merged_env: dict[str, str] = {
        "PYTHONUNBUFFERED": "1",
        "REPO_ROOT": ".",
    }
    merged_env.update(existing_env)
    merged_env["PYTHONUNBUFFERED"] = "1"
    if reset_mcp_config or not (existing_env.get("REPO_ROOT") or "").strip():
        merged_env["REPO_ROOT"] = "."

    mcp_config_data = {
        "mcpServers": {
            "adk-dev-flow": {
                # pythonw: GUI-subsystem interpreter — no console window flash on
                # Windows when the host spawns us repeatedly (session start / reload).
                "command": existing_command or "pythonw",
                "args": existing_args if existing_args is not None else [
                    "-m",
                    "adk_dev_flow.mcp_server",
                ],
                "env": merged_env,
            }
        }
    }
    mcp_json_text = json.dumps(mcp_config_data, ensure_ascii=False, indent=2) + "\n"
    (target / "mcp_config.json").write_text(mcp_json_text, encoding="utf-8")
    # CodeBuddy discovers plugin MCP servers via `.mcp.json` at the plugin root;
    # `mcp_config.json` is the Gemini CLI convention. Emit both from one config.
    (target / ".mcp.json").write_text(mcp_json_text, encoding="utf-8")

    # 3. assets/logo.svg & assets/dashboard.html
    assets_dir = target / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    (assets_dir / "logo.svg").write_text(generate_logo_svg(), encoding="utf-8")
    src_dashboard = root / "src" / "adk_dev_flow" / "templates" / "dashboard.html"
    if src_dashboard.exists():
        shutil.copy2(src_dashboard, assets_dir / "dashboard.html")

    # 4. skills/deterministic-dev/SKILL.md
    skills_dir = target / "skills" / "deterministic-dev"
    skills_dir.mkdir(parents=True, exist_ok=True)
    src_skill = root / "src" / "adk_dev_flow" / "templates" / "SKILL.md"
    if src_skill.exists():
        shutil.copy2(src_skill, skills_dir / "SKILL.md")
    else:
        # Fallback if path differs
        (skills_dir / "SKILL.md").write_text("# deterministic-dev\n", encoding="utf-8")

    # 5. rules/AGENTS.md (plain markdown without YAML frontmatter)
    rules_dir = target / "rules"
    rules_dir.mkdir(parents=True, exist_ok=True)
    src_rules = root / "src" / "adk_dev_flow" / "templates" / "engineering_rules.md"
    if src_rules.exists():
        raw_rules = src_rules.read_text(encoding="utf-8")
        clean_rules = strip_yaml_frontmatter(raw_rules)
        (rules_dir / "AGENTS.md").write_text(clean_rules + "\n", encoding="utf-8")
    else:
        (rules_dir / "AGENTS.md").write_text("# Engineering Invariants\n", encoding="utf-8")

    # 5b. hooks/ — PreToolUse commit gate (L1'): hooks.json + standalone script
    hooks_dir = target / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    src_hooks = root / "src" / "adk_dev_flow" / "templates" / "hooks"
    for hook_file in ("hooks.json", "enforce_flow.py"):
        src_hook = src_hooks / hook_file
        if src_hook.exists():
            shutil.copy2(src_hook, hooks_dir / hook_file)

    # 6. sidecars/dashboard/sidecar.json (Antigravity Aux Pane UI Extension)
    sidecar_dir = target / "sidecars" / "dashboard"
    sidecar_dir.mkdir(parents=True, exist_ok=True)
    sidecar_file = sidecar_dir / "sidecar.json"
    sc_command = "pythonw"
    sc_args: list[str] = [
        "-m",
        "adk_dev_flow.dashboard",
        "--port",
        "${port}",
    ]
    sc_env: dict[str, str] | None = None
    if not reset_mcp_config and sidecar_file.is_file():
        try:
            prev_sc = json.loads(sidecar_file.read_text(encoding="utf-8"))
            if isinstance(prev_sc, dict):
                cmd_val = prev_sc.get("command")
                if isinstance(cmd_val, str) and cmd_val.strip():
                    sc_command = cmd_val.strip()
                args_val = prev_sc.get("args")
                if isinstance(args_val, list) and args_val:
                    sc_args = [str(a) for a in args_val]
                env_val = prev_sc.get("env")
                if isinstance(env_val, dict) and env_val:
                    sc_env = {str(k): str(v) for k, v in env_val.items()}
        except Exception:
            pass

    sidecar_data: dict[str, Any] = {
        "command": sc_command,
        "args": sc_args,
        "restart_policy": "always",
        "display_name": "ADK 像素工坊看板",
        "description": "ADK 确定性研发流水线像素卡通工人工位动画实时监控看板",
        "has_web_ui": True,
        "agent_permissions": {
            "allows_user_interactions": False
        },
        "ui_config": {
            "display_name": "ADK 像素工坊看板",
            "views": [
                {
                    "path": "/",
                    "entrypoint": "SIDECAR_UI_ENTRYPOINT_AUX_PANE",
                    "title": "ADK 像素工坊看板"
                }
            ]
        }
    }
    if sc_env is not None:
        sidecar_data["env"] = sc_env
    sidecar_file.write_text(
        json.dumps(sidecar_data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # 7. README.md
    readme_content = f"""# ADK Deterministic Dev Flow Plugin (v{version})

面向所有 Agent 的确定性研发流水线插件包。

## 核心特性
- 🛠️ **22 个 FastMCP 原子工具**：包括 `flow_init`, `flow_analyze_impact`, `flow_preflight_test`, `flow_pre_critic`, `flow_pre_critic_from_file`, `flow_lock_spec`, `flow_dispatch`, `flow_dashboard` 等。
- 🌲 **AST 代码图谱与影响面分析**：自动推导修改的爆炸半径与测试集。
- 🎨 **像素工坊工位动画看板**：支持 Aux Pane 侧边栏（Sidecar / MCP App）及内联与独立 Web 渲染。
- 🛡️ **物理沙箱与 TDD Red 强制契约**：杜绝非白名单越权修改与非确定性 AI 输出破坏生产。

## 安装与使用
当此插件启用后，Agent 自动获取 `deterministic-dev` 研发技能、像素工坊看板与强一致性工程规范。
"""
    (target / "README.md").write_text(readme_content, encoding="utf-8")

    return {
        "target_dir": str(target),
        "version": version,
        "files_generated": [
            "plugin.json",
            ".codebuddy-plugin/plugin.json",
            "mcp_config.json",
            ".mcp.json",
            "assets/logo.svg",
            "assets/dashboard.html",
            "sidecars/dashboard/sidecar.json",
            "hooks/hooks.json",
            "hooks/enforce_flow.py",
            "skills/deterministic-dev/SKILL.md",
            "rules/AGENTS.md",
            "README.md",
        ],
    }


def sync_mcp_tool_schemas(extra_dirs: list[Path] | None = None) -> list[str]:
    """Export tool JSON schemas for all registered FastMCP tools into Antigravity MCP cache directories."""
    import asyncio
    from adk_dev_flow.mcp_server import create_mcp_server

    try:
        mcp, _ = create_mcp_server()
        tools = asyncio.run(mcp.list_tools())
    except Exception:
        return []

    user_home = Path.home()
    target_dirs: list[Path] = [
        user_home / ".gemini" / "antigravity" / "mcp" / "adk-dev-flow",
        user_home / ".gemini" / "antigravity" / "mcp" / "adk-dev-flow_adk-dev-flow",
    ]
    if extra_dirs:
        target_dirs.extend(extra_dirs)

    expected_filenames = {f"{t.name}.json" for t in tools}
    written: list[str] = []
    for d in target_dirs:
        try:
            if d.parent.exists():
                d.mkdir(parents=True, exist_ok=True)
                for existing_json in d.glob("*.json"):
                    if existing_json.name not in expected_filenames:
                        try:
                            existing_json.unlink()
                        except OSError:
                            pass
                for t in tools:
                    schema_data = {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    }
                    out_path = d / f"{t.name}.json"
                    out_path.write_text(
                        json.dumps(schema_data, ensure_ascii=False) + "\n",
                        encoding="utf-8",
                    )
                    written.append(str(out_path))
        except Exception:
            continue
    return written


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hash_package_dir(pkg_dir: Path) -> str | None:
    """Compute a deterministic digest of *.py and templates/** inside *pkg_dir*."""
    resolved = pkg_dir.resolve()
    if not resolved.is_dir():
        return None
    hasher = hashlib.sha256()
    watched_files: list[Path] = list(sorted(resolved.glob("*.py")))
    tpl_dir = resolved / "templates"
    if tpl_dir.is_dir():
        watched_files.extend(sorted(p for p in tpl_dir.rglob("*") if p.is_file()))
    if not watched_files:
        return None
    for path in watched_files:
        rel = path.relative_to(resolved).as_posix()
        hasher.update(rel.encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(path.read_bytes())
        hasher.update(b"\x00")
    return hasher.hexdigest()


def compute_runtime_package_fingerprint(package_dir: Path | None = None) -> str | None:
    """Compute digest of the running adk_dev_flow package directory itself."""
    target = package_dir if package_dir is not None else Path(__file__).resolve().parent
    return _hash_package_dir(target)


def compute_source_runtime_fingerprint(repo_root: Path) -> str | None:
    """Compute a deterministic digest of adk_dev_flow runtime code & templates under *repo_root*.

    Returns ``None`` for external repositories that do not contain ``src/adk_dev_flow``.
    """
    return _hash_package_dir(repo_root.resolve() / "src" / "adk_dev_flow")


def _compare_bundle_against_source(root: Path, target_dir: Path) -> dict[str, Any]:
    """Compare generated plugin bundle artifacts in *target_dir* against *root* templates."""
    expected_version = extract_pyproject_version(root)
    drifted: list[str] = []
    target = target_dir.resolve()
    if not target.is_dir():
        return {
            "target_dir": str(target),
            "exists": False,
            "in_sync": False,
            "expected_version": expected_version,
            "actual_version": None,
            "drifted_files": ["(plugin directory missing)"],
        }

    actual_version: str | None = None
    for manifest_rel in ("plugin.json", ".codebuddy-plugin/plugin.json"):
        mf = target / manifest_rel
        mf_version: str | None = None
        if mf.is_file():
            try:
                mf_version = str(json.loads(mf.read_text(encoding="utf-8")).get("version") or "")
            except Exception:
                mf_version = None
        if manifest_rel == "plugin.json":
            actual_version = mf_version
        if mf_version != expected_version:
            drifted.append(f"{manifest_rel} (version {mf_version!r} != {expected_version!r})")

    readme_file = target / "README.md"
    if not readme_file.is_file():
        drifted.append("README.md (missing)")
    elif f"(v{expected_version})" not in readme_file.read_text(encoding="utf-8", errors="replace"):
        drifted.append(f"README.md (missing v{expected_version})")

    tpl_dir = root / "src" / "adk_dev_flow" / "templates"
    expected_pairs: list[tuple[str, bytes]] = []
    src_skill = tpl_dir / "SKILL.md"
    if src_skill.is_file():
        expected_pairs.append(("skills/deterministic-dev/SKILL.md", src_skill.read_bytes()))
    src_rules = tpl_dir / "engineering_rules.md"
    text_normalized_pairs: list[tuple[str, str]] = []
    if src_rules.is_file():
        clean_rules = strip_yaml_frontmatter(src_rules.read_text(encoding="utf-8")) + "\n"
        text_normalized_pairs.append(("rules/AGENTS.md", clean_rules.replace("\r\n", "\n")))
    src_dash = tpl_dir / "dashboard.html"
    if src_dash.is_file():
        expected_pairs.append(("assets/dashboard.html", src_dash.read_bytes()))
    for hook_name in ("hooks.json", "enforce_flow.py"):
        src_hook = tpl_dir / "hooks" / hook_name
        if src_hook.is_file():
            expected_pairs.append((f"hooks/{hook_name}", src_hook.read_bytes()))

    for rel_dest, expected_bytes in expected_pairs:
        dest_file = target / rel_dest
        if not dest_file.is_file():
            drifted.append(f"{rel_dest} (missing)")
        elif _sha256_bytes(dest_file.read_bytes()) != _sha256_bytes(expected_bytes):
            drifted.append(f"{rel_dest} (sha256 mismatch)")

    for rel_dest, expected_text in text_normalized_pairs:
        dest_file = target / rel_dest
        if not dest_file.is_file():
            drifted.append(f"{rel_dest} (missing)")
        else:
            actual_text = dest_file.read_text(encoding="utf-8").replace("\r\n", "\n")
            if _sha256_bytes(actual_text.encode("utf-8")) != _sha256_bytes(expected_text.encode("utf-8")):
                drifted.append(f"{rel_dest} (sha256 mismatch)")

    return {
        "target_dir": str(target),
        "exists": True,
        "in_sync": len(drifted) == 0,
        "expected_version": expected_version,
        "actual_version": actual_version,
        "drifted_files": drifted,
    }


def check_plugin_sync_status(
    repo_root: Path,
    *,
    check_global: bool = True,
    global_target: Path | None = None,
) -> dict[str, Any]:
    """Verify whether built-in plugin/ and global plugin match src/adk_dev_flow/templates."""
    root = repo_root.resolve()
    repo_status = _compare_bundle_against_source(root, root / "plugin" / "adk-dev-flow")
    global_status: dict[str, Any] | None = None
    in_sync = repo_status["in_sync"]
    if check_global:
        g_dir = global_target or (get_default_gemini_plugins_dir() / "adk-dev-flow")
        global_status = _compare_bundle_against_source(root, g_dir)
        in_sync = in_sync and global_status["in_sync"]
    return {
        "in_sync": in_sync,
        "repo_plugin": repo_status,
        "global_plugin": global_status,
    }


def sync_plugin_all(
    repo_root: Path,
    install_global: bool = True,
    *,
    reset_mcp_config: bool = False,
) -> dict[str, Any]:
    """Synchronize plugin files into the repo's plugin/ directory, ~/.gemini/config/plugins/adk-dev-flow, and the repo's CodeBuddy local marketplace manifest."""
    root = repo_root.resolve()
    repo_plugin_dir = root / "plugin" / "adk-dev-flow"
    repo_res = build_plugin_bundle(root, repo_plugin_dir, reset_mcp_config=reset_mcp_config)

    manifest_path = write_codebuddy_marketplace_manifest(root, repo_res["version"])

    global_res = None
    schemas_written: list[str] = []
    if install_global:
        global_target = get_default_gemini_plugins_dir() / "adk-dev-flow"
        global_res = build_plugin_bundle(root, global_target, reset_mcp_config=reset_mcp_config)
        schemas_written = sync_mcp_tool_schemas()

    return {
        "repo_plugin": repo_res,
        "global_plugin": global_res,
        "codebuddy_manifest": str(manifest_path),
        "schemas_written": schemas_written,
        "sync_status": check_plugin_sync_status(root, check_global=install_global),
    }


def cli_main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="adk-dev-flow-sync-plugin",
        description="Build and synchronize adk-dev-flow plugin to repo, global ~/.gemini/config/plugins, and the repo's CodeBuddy local marketplace.",
    )
    parser.add_argument(
        "--repo-root",
        default=".",
        help="Repository root directory (default: current directory).",
    )
    parser.add_argument(
        "--no-global",
        action="store_true",
        help="Do not synchronize to global ~/.gemini/config/plugins directory.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check plugin/template sync status without writing files; exits 1 on drift.",
    )
    parser.add_argument(
        "--reset-mcp-config",
        action="store_true",
        help="Reset existing mcp_config.json/.mcp.json command and REPO_ROOT to template defaults.",
    )
    args = parser.parse_args(argv)

    root = Path(args.repo_root).resolve()
    if args.check:
        status = check_plugin_sync_status(root, check_global=not args.no_global)
        print(json.dumps(status, ensure_ascii=False, indent=2))
        return 0 if status["in_sync"] else 1

    res = sync_plugin_all(
        root,
        install_global=not args.no_global,
        reset_mcp_config=args.reset_mcp_config,
    )

    print("=" * 60)
    print("🔌 ADK Dev Flow Plugin 同步构建完成")
    print("=" * 60)
    print(f"📦 仓库内置插件路径: {res['repo_plugin']['target_dir']}")
    if res['global_plugin']:
        print(f"🌐 全局 Agent 插件路径: {res['global_plugin']['target_dir']}")
    if res.get('schemas_written'):
        print(f"🛠️  同步 FastMCP 工具架构缓存: {len(res['schemas_written'])} 个 Schema 文件已更新")
    print(f"🧩 CodeBuddy marketplace 清单: {res['codebuddy_manifest']}")
    print(f"   安装: codebuddy plugin marketplace add <repo-root> && codebuddy plugin install adk-dev-flow@adk-dev-flow-local")
    print(f"🏷️  版本: v{res['repo_plugin']['version']}")
    print("📑 生成组件:")
    for f in res['repo_plugin']['files_generated']:
        print(f"  - {f}")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(cli_main())
