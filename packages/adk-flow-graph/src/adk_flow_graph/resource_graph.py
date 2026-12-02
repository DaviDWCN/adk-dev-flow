"""Lightweight pluggable scanners for non-Python repository assets (JSON/TOML/YAML/HTML/JS/TS)."""

from __future__ import annotations

import json
import posixpath
import re
try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    try:
        import tomli as tomllib  # type: ignore[import-not-found]
    except ModuleNotFoundError:
        tomllib = None  # type: ignore[assignment]
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Protocol


RESOURCE_EXTENSIONS: tuple[str, ...] = (
    ".json",
    ".toml",
    ".yml",
    ".yaml",
    ".html",
    ".js",
    ".mjs",
    ".ts",
    ".tsx",
)

_PY_ENTRYPOINT_RE = re.compile(r"^([a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)+)(?::([a-zA-Z_][a-zA-Z0-9_]*))?$")
_PY_MODULE_FLAG_RE = re.compile(r"\bpython[w3]?(?:\.exe)?\s+-m\s+([a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)*)")
_ENV_VAR_PREFIX_RE = re.compile(r"^\$\{[^}]+\}[/\\]?")
_API_ROUTE_RE = re.compile(r"['\"`](/api/[a-zA-Z0-9_./-]+)['\"`]")
_JS_IMPORT_RE = re.compile(
    r"""(?:import|export)\s+(?:[^'"]*?\s+from\s+)?['"]([^'"]+)['"]|"""
    r"""(?:require|import)\(\s*['"]([^'"]+)['"]\s*\)"""
)
_YAML_KV_RE = re.compile(r"^[^#\n]*?:\s*['\"]?([^'\"\n#]+?)['\"]?\s*$", re.MULTILINE)
_YAML_LIST_RE = re.compile(r"^\s*-\s+['\"]?([^'\"\n#]+?)['\"]?\s*$", re.MULTILINE)


@dataclass
class ResourceScanResult:
    """Extracted cross-file references and endpoints from a non-Python repository file."""

    file_path: str
    kind: str
    referenced_paths: set[str] = field(default_factory=set)
    referenced_symbols: set[str] = field(default_factory=set)
    exposed_endpoints: set[str] = field(default_factory=set)

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_path": self.file_path,
            "kind": self.kind,
            "referenced_paths": sorted(self.referenced_paths),
            "referenced_symbols": sorted(self.referenced_symbols),
            "exposed_endpoints": sorted(self.exposed_endpoints),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> ResourceScanResult:
        return cls(
            file_path=d.get("file_path", ""),
            kind=d.get("kind", "resource"),
            referenced_paths=set(d.get("referenced_paths", [])),
            referenced_symbols=set(d.get("referenced_symbols", [])),
            exposed_endpoints=set(d.get("exposed_endpoints", [])),
        )


class ResourceScanner(Protocol):
    """Protocol for pluggable non-Python resource scanners."""

    extensions: tuple[str, ...]

    def scan(self, rel_path: str, content: str, repo_files: set[str]) -> ResourceScanResult:
        """Scan resource content and return resolved repo paths, symbol refs, and endpoints."""
        ...


def _normalize_candidate_path(raw: str, source_rel: str, repo_files: set[str]) -> set[str]:
    """Resolve a raw path string (possibly relative or env-prefixed) against known repo_files."""
    cleaned = raw.strip().strip("\"'`")
    if not cleaned or cleaned.startswith(("http://", "https://", "//", "data:", "mailto:", "#")):
        return set()
    cleaned = cleaned.split("#", 1)[0].split("?", 1)[0].replace("\\", "/")
    cleaned = _ENV_VAR_PREFIX_RE.sub("", cleaned).lstrip("/")
    if not cleaned:
        return set()

    matched: set[str] = set()
    if cleaned in repo_files:
        matched.add(cleaned)

    # Walk ancestor directories of source_rel (handles bundle-relative refs like hooks/hooks.json -> assets/panel.html)
    cur_dir = posixpath.dirname(source_rel)
    visited_dirs: list[str] = []
    while True:
        visited_dirs.append(cur_dir)
        if not cur_dir:
            break
        parent = posixpath.dirname(cur_dir)
        if parent == cur_dir:
            break
        cur_dir = parent

    for base_dir in visited_dirs:
        joined = posixpath.normpath(posixpath.join(base_dir, cleaned) if base_dir else cleaned)
        if joined.startswith("../"):
            continue
        if joined in repo_files:
            matched.add(joined)
        else:
            for ext in (".ts", ".tsx", ".js", ".mjs", "/index.ts", "/index.js"):
                cand = f"{joined}{ext}"
                if cand in repo_files:
                    matched.add(cand)
    return matched


def _extract_string_tokens(raw_val: str) -> list[str]:
    """Split shell command strings or keep scalar string for path/entrypoint matching."""
    tokens = [raw_val]
    if " " in raw_val or "\t" in raw_val:
        for part in re.split(r"[\s\"']+", raw_val):
            if part:
                tokens.append(part)
    return tokens


_NON_PYTHON_ASSET_SUFFIXES: tuple[str, ...] = (
    ".md",
    ".markdown",
    ".txt",
    ".rst",
    ".json",
    ".toml",
    ".yml",
    ".yaml",
    ".html",
    ".htm",
    ".css",
    ".scss",
    ".js",
    ".mjs",
    ".ts",
    ".tsx",
    ".svg",
    ".png",
    ".jpg",
    ".jpeg",
    ".lock",
    ".cfg",
    ".ini",
    ".sh",
    ".bat",
    ".ps1",
    ".py",
)


def _collect_string_refs(
    raw_val: str,
    rel_path: str,
    repo_files: set[str],
    out_paths: set[str],
    out_symbols: set[str],
    out_endpoints: set[str],
) -> None:
    for m in _PY_MODULE_FLAG_RE.finditer(raw_val):
        out_symbols.add(m.group(1))
    for ep in re.findall(r"(/api/[a-zA-Z0-9_./-]+)", raw_val):
        out_endpoints.add(ep)

    for tok in _extract_string_tokens(raw_val):
        clean_tok = tok.strip()
        m_ep = _PY_ENTRYPOINT_RE.match(clean_tok)
        if m_ep:
            mod, sym = m_ep.group(1), m_ep.group(2)
            # Filter out version strings or non-Python resource filenames like README.md
            if not any(seg.isdigit() for seg in mod.split(".")) and not (
                sym is None and mod.lower().endswith(_NON_PYTHON_ASSET_SUFFIXES)
            ):
                out_symbols.add(f"{mod}:{sym}" if sym else mod)
        if "/" in tok or "." in tok:
            for hit in _normalize_candidate_path(tok, rel_path, repo_files):
                if hit != rel_path:
                    out_paths.add(hit)


class JsonConfigScanner:
    """Scanner for JSON manifests, hook descriptors, MCP configs, and package files."""

    extensions: tuple[str, ...] = (".json",)

    def scan(self, rel_path: str, content: str, repo_files: set[str]) -> ResourceScanResult:
        paths: set[str] = set()
        symbols: set[str] = set()
        endpoints: set[str] = set()
        try:
            parsed = json.loads(content)
        except Exception:
            return ResourceScanResult(file_path=rel_path, kind="json_config")

        stack: list[Any] = [parsed]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                stack.extend(item.values())
            elif isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, str):
                _collect_string_refs(item, rel_path, repo_files, paths, symbols, endpoints)

        return ResourceScanResult(
            file_path=rel_path,
            kind="json_config",
            referenced_paths=paths,
            referenced_symbols=symbols,
            exposed_endpoints=endpoints,
        )


class TomlConfigScanner:
    """Scanner for TOML project manifests (pyproject.toml script entrypoints and paths)."""

    extensions: tuple[str, ...] = (".toml",)

    def scan(self, rel_path: str, content: str, repo_files: set[str]) -> ResourceScanResult:
        paths: set[str] = set()
        symbols: set[str] = set()
        endpoints: set[str] = set()
        try:
            parsed = tomllib.loads(content)
        except Exception:
            return ResourceScanResult(file_path=rel_path, kind="toml_config")

        stack: list[Any] = [parsed]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                stack.extend(item.values())
            elif isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, str):
                _collect_string_refs(item, rel_path, repo_files, paths, symbols, endpoints)

        return ResourceScanResult(
            file_path=rel_path,
            kind="toml_config",
            referenced_paths=paths,
            referenced_symbols=symbols,
            exposed_endpoints=endpoints,
        )


class YamlConfigScanner:
    """Scanner for YAML CI workflows and configuration files."""

    extensions: tuple[str, ...] = (".yml", ".yaml")

    def scan(self, rel_path: str, content: str, repo_files: set[str]) -> ResourceScanResult:
        paths: set[str] = set()
        symbols: set[str] = set()
        endpoints: set[str] = set()
        for pat in (_YAML_KV_RE, _YAML_LIST_RE):
            for match in pat.finditer(content):
                _collect_string_refs(match.group(1), rel_path, repo_files, paths, symbols, endpoints)
        return ResourceScanResult(
            file_path=rel_path,
            kind="yaml_config",
            referenced_paths=paths,
            referenced_symbols=symbols,
            exposed_endpoints=endpoints,
        )


class _HtmlLinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.asset_refs: list[str] = []
        self.inline_scripts: list[str] = []
        self._in_script = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag in ("script", "img", "iframe", "source") and attr_map.get("src"):
            self.asset_refs.append(attr_map["src"] or "")
        if tag == "link" and attr_map.get("href"):
            self.asset_refs.append(attr_map["href"] or "")
        if tag == "script" and not attr_map.get("src"):
            self._in_script = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._in_script = False

    def handle_data(self, data: str) -> None:
        if self._in_script and data:
            self.inline_scripts.append(data)


class HtmlTemplateScanner:
    """Scanner for HTML templates referencing JS/CSS assets and API routes."""

    extensions: tuple[str, ...] = (".html",)

    def scan(self, rel_path: str, content: str, repo_files: set[str]) -> ResourceScanResult:
        paths: set[str] = set()
        endpoints: set[str] = set()
        parser = _HtmlLinkParser()
        try:
            parser.feed(content)
            parser.close()
        except Exception:
            return ResourceScanResult(file_path=rel_path, kind="html")

        for ref in parser.asset_refs:
            for hit in _normalize_candidate_path(ref, rel_path, repo_files):
                if hit != rel_path:
                    paths.add(hit)

        for script_body in parser.inline_scripts:
            for m in _JS_IMPORT_RE.finditer(script_body):
                mod_ref = m.group(1) or m.group(2) or ""
                if mod_ref.startswith("."):
                    for hit in _normalize_candidate_path(mod_ref, rel_path, repo_files):
                        if hit != rel_path:
                            paths.add(hit)
            for ep in _API_ROUTE_RE.findall(script_body):
                endpoints.add(ep)

        for ep in _API_ROUTE_RE.findall(content):
            endpoints.add(ep)

        return ResourceScanResult(
            file_path=rel_path,
            kind="html",
            referenced_paths=paths,
            exposed_endpoints=endpoints,
        )


class JsTsScanner:
    """Scanner for JavaScript and TypeScript ESM/CJS imports and API route references."""

    extensions: tuple[str, ...] = (".js", ".mjs", ".ts", ".tsx")

    def scan(self, rel_path: str, content: str, repo_files: set[str]) -> ResourceScanResult:
        paths: set[str] = set()
        endpoints: set[str] = set()
        for m in _JS_IMPORT_RE.finditer(content):
            mod_ref = (m.group(1) or m.group(2) or "").strip()
            if mod_ref.startswith("."):
                for hit in _normalize_candidate_path(mod_ref, rel_path, repo_files):
                    if hit != rel_path:
                        paths.add(hit)
        for ep in _API_ROUTE_RE.findall(content):
            endpoints.add(ep)

        return ResourceScanResult(
            file_path=rel_path,
            kind="js_ts",
            referenced_paths=paths,
            exposed_endpoints=endpoints,
        )


DEFAULT_RESOURCE_SCANNERS: tuple[ResourceScanner, ...] = (
    JsonConfigScanner(),
    TomlConfigScanner(),
    YamlConfigScanner(),
    HtmlTemplateScanner(),
    JsTsScanner(),
)

_EXT_TO_SCANNER: dict[str, ResourceScanner] = {
    ext: scanner for scanner in DEFAULT_RESOURCE_SCANNERS for ext in scanner.extensions
}


def is_scannable_resource(rel_path: str) -> bool:
    """Return True when rel_path has a supported non-Python resource extension."""
    low = rel_path.lower()
    return any(low.endswith(ext) for ext in _EXT_TO_SCANNER)


def scan_resource_file(
    rel_path: str,
    content: str,
    repo_files: set[str],
    scanners: tuple[ResourceScanner, ...] | None = None,
) -> ResourceScanResult | None:
    """Scan a non-Python resource file with the matching scanner, if supported."""
    low = rel_path.lower()
    scanner: ResourceScanner | None = None
    if scanners is None:
        for ext, registered in _EXT_TO_SCANNER.items():
            if low.endswith(ext):
                scanner = registered
                break
    else:
        for custom in scanners:
            if any(low.endswith(ext) for ext in custom.extensions):
                scanner = custom
                break
    if scanner is None:
        return None
    return scanner.scan(rel_path, content, repo_files)
