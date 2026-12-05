from __future__ import annotations

import ast
import builtins
import os
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from adk_flow_graph.cpg import (
    CfgEdge,
    CfgNode,
    CpgBuilder,
    CpgEdge,
    CpgStore,
    DfgEdge,
    FileCpg,
    _get_call_name,
    compute_content_hash,
    compute_git_blob_oid,
    iter_arg_names,
)
from adk_flow_graph.resource_graph import (
    ResourceScanResult,
    is_scannable_resource,
    scan_resource_file,
)


def _method_assigns_self(method: ast.AST, attr_name: str) -> bool:
    """True when a method binds ``self.<attr_name>`` (instance field, not a class stmt)."""
    for inner in ast.walk(method):
        target: ast.expr | None = None
        if isinstance(inner, ast.Assign):
            for candidate in inner.targets:
                if isinstance(candidate, ast.Attribute):
                    target = candidate
                    break
        elif isinstance(inner, ast.AnnAssign) and isinstance(inner.target, ast.Attribute):
            target = inner.target
        if (
            isinstance(target, ast.Attribute)
            and isinstance(target.value, ast.Name)
            and target.value.id == "self"
            and target.attr == attr_name
        ):
            return True
    return False


class SymbolKind(str, Enum):
    MODULE = "module"
    CLASS = "class"
    FUNCTION = "function"
    ASYNC_FUNCTION = "async_function"
    METHOD = "method"


@dataclass
class SymbolDef:
    name: str
    kind: SymbolKind
    line_start: int
    line_end: int
    signature: str
    docstring: str | None = None
    decorators: list[str] = field(default_factory=list)
    calls: set[str] = field(default_factory=set)
    parameters: list[str] = field(default_factory=list)
    param_defaults: dict[str, str] = field(default_factory=dict)
    return_annotation: str | None = None
    is_local: bool = False
    bases: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind.value if isinstance(self.kind, SymbolKind) else str(self.kind),
            "line_start": self.line_start,
            "line_end": self.line_end,
            "signature": self.signature,
            "docstring": self.docstring,
            "decorators": list(self.decorators),
            "calls": sorted(list(self.calls)),
            "parameters": list(self.parameters),
            "param_defaults": dict(self.param_defaults),
            "return_annotation": self.return_annotation,
            "is_local": self.is_local,
            "bases": list(self.bases),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> SymbolDef:
        kind_raw = d.get("kind", "function")
        try:
            kind = SymbolKind(kind_raw)
        except Exception:
            kind = SymbolKind.FUNCTION
        return cls(
            name=d["name"],
            kind=kind,
            line_start=d.get("line_start", 1),
            line_end=d.get("line_end", 1),
            signature=d.get("signature", ""),
            docstring=d.get("docstring"),
            decorators=d.get("decorators", []),
            calls=set(d.get("calls", [])),
            parameters=d.get("parameters", []),
            param_defaults=d.get("param_defaults", {}),
            return_annotation=d.get("return_annotation"),
            is_local=d.get("is_local", False),
            bases=list(d.get("bases", [])),
        )


@dataclass
class FileAstInfo:
    file_path: str  # Relative to repo_root (e.g., 'src/adk_dev_flow/models.py')
    imports: list[str] = field(default_factory=list)
    internal_imports: list[str] = field(default_factory=list)
    definitions: dict[str, SymbolDef] = field(default_factory=dict)
    syntax_valid: bool = True
    syntax_error: str | None = None
    mtime: float = 0.0
    endpoints: list[str] = field(default_factory=list)
    external_types: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_path": self.file_path,
            "imports": list(self.imports),
            "internal_imports": list(self.internal_imports),
            "definitions": {k: v.to_dict() for k, v in self.definitions.items()},
            "syntax_valid": self.syntax_valid,
            "syntax_error": self.syntax_error,
            "mtime": self.mtime,
            "endpoints": list(self.endpoints),
            "external_types": list(self.external_types),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> FileAstInfo:
        defs = {k: SymbolDef.from_dict(v) for k, v in d.get("definitions", {}).items()}
        return cls(
            file_path=d.get("file_path", ""),
            imports=d.get("imports", []),
            internal_imports=d.get("internal_imports", []),
            definitions=defs,
            syntax_valid=d.get("syntax_valid", True),
            syntax_error=d.get("syntax_error"),
            mtime=d.get("mtime", 0.0),
            endpoints=list(d.get("endpoints", [])),
            external_types=list(d.get("external_types", [])),
        )


@dataclass
class ImpactReport:
    target_paths: list[str]
    impacted_production_files: list[str] = field(default_factory=list)
    impacted_test_files: list[str] = field(default_factory=list)
    suggested_allowed_paths: list[str] = field(default_factory=list)
    focused_allowed_paths: list[str] = field(default_factory=list)
    focused_production_paths: list[str] = field(default_factory=list)
    focused_test_paths: list[str] = field(default_factory=list)
    upstream_dependencies: list[str] = field(default_factory=list)
    impacted_callers: list[str] = field(default_factory=list)
    impacted_docs: list[str] = field(default_factory=list)
    impacted_resources: list[str] = field(default_factory=list)
    summary: str = ""
    ambiguous_symbols: dict[str, list[str]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_paths": self.target_paths,
            "impacted_production_files": self.impacted_production_files,
            "impacted_test_files": self.impacted_test_files,
            "suggested_allowed_paths": self.suggested_allowed_paths,
            "focused_allowed_paths": self.focused_allowed_paths,
            "focused_production_paths": self.focused_production_paths,
            "focused_test_paths": self.focused_test_paths,
            "upstream_dependencies": self.upstream_dependencies,
            "impacted_callers": self.impacted_callers,
            "impacted_docs": list(self.impacted_docs),
            "impacted_resources": list(self.impacted_resources),
            "summary": self.summary,
            "ambiguous_symbols": {k: list(v) for k, v in self.ambiguous_symbols.items()},
        }


@dataclass
class AstDiffReport:
    file_path: str
    syntax_ok: bool = True
    syntax_error: str | None = None
    breaking_issues: list[str] = field(default_factory=list)
    dangerous_nodes: list[str] = field(default_factory=list)

    @property
    def has_issues(self) -> bool:
        return (not self.syntax_ok) or bool(self.breaking_issues) or bool(self.dangerous_nodes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_path": self.file_path,
            "syntax_ok": self.syntax_ok,
            "syntax_error": self.syntax_error,
            "breaking_issues": self.breaking_issues,
            "dangerous_nodes": self.dangerous_nodes,
            "has_issues": self.has_issues,
        }


def _extract_annotation_type_name(ann: ast.AST | None) -> str | None:
    """Extract a simple class name from common type annotations (Name, Optional[X], X | None)."""
    if ann is None:
        return None
    if isinstance(ann, ast.Name):
        return ann.id if ann.id not in ("None", "Any") else None
    if isinstance(ann, ast.Attribute):
        return ann.attr
    if isinstance(ann, ast.Constant) and isinstance(ann.value, str):
        raw = ann.value.strip().split("[", 1)[0].split(".")[-1].strip()
        return raw if raw and raw not in ("None", "Any") else None
    if isinstance(ann, ast.Subscript):
        base = _get_call_name(ann.value)
        if base in ("Optional", "typing.Optional"):
            return _extract_annotation_type_name(ann.slice)
        if base in ("Union", "typing.Union") and isinstance(ann.slice, ast.Tuple):
            for elt in ann.slice.elts:
                resolved = _extract_annotation_type_name(elt)
                if resolved:
                    return resolved
    if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):
        return _extract_annotation_type_name(ann.left) or _extract_annotation_type_name(ann.right)
    return None


def _infer_expr_type_name(expr: ast.AST | None) -> str | None:
    """Infer class name from simple constructor calls like ClassName(...) or mod.ClassName(...)."""
    if expr is None or not isinstance(expr, ast.Call):
        return None
    callee = expr.func
    if isinstance(callee, ast.Name) and callee.id and callee.id[0].isupper():
        return callee.id
    if isinstance(callee, ast.Attribute) and callee.attr and callee.attr[0].isupper():
        return callee.attr
    return None


class SymbolVisitor(ast.NodeVisitor):
    """Walk an AST to collect definitions and references."""

    def __init__(self, source_lines: list[str]) -> None:
        self.source_lines = source_lines
        self.definitions: dict[str, SymbolDef] = {}
        self.current_class: str | None = None
        self.current_symbol: SymbolDef | None = None
        self.scope_stack: list[SymbolDef] = []
        self._var_types_stack: list[dict[str, str]] = [{}]
        self._import_aliases: dict[str, str] = {}
        self._func_return_types: dict[str, str] = {}
        self._class_attr_types: dict[str, dict[str, str]] = {}
        self.endpoints: set[str] = set()
        self.external_types: set[str] = set()

    def _resolve_alias_type(self, type_name: str | None) -> str | None:
        if not type_name:
            return None
        resolved = self._import_aliases.get(type_name, type_name)
        return resolved.split(".")[-1] if "." in resolved else resolved

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.asname:
                self._import_aliases[alias.asname] = alias.name

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        mod_root = (node.module or "").split(".", 1)[0]
        is_stdlib = bool(mod_root and mod_root in sys.stdlib_module_names and not getattr(node, "level", 0))
        for alias in node.names:
            if alias.name != "*":
                if is_stdlib and alias.name and alias.name[0].isupper():
                    self.external_types.add(alias.asname or alias.name)
                if alias.asname:
                    self._import_aliases[alias.asname] = alias.name

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str) and node.value.startswith("/api/"):
            ep = node.value.split("?", 1)[0].rstrip("/")
            if ep:
                self.endpoints.add(ep)

    def _lookup_var_type(self, name: str) -> str | None:
        for scope in reversed(self._var_types_stack):
            if name in scope:
                return scope[name]
        return None

    def _resolve_expr_type(self, expr: ast.AST | None) -> str | None:
        if expr is None:
            return None
        if isinstance(expr, ast.Name):
            local_t = self._lookup_var_type(expr.id)
            if local_t:
                return local_t
            aliased = self._import_aliases.get(expr.id)
            if aliased:
                leaf = aliased.split(".")[-1]
                if leaf and leaf[0].isupper():
                    return leaf
            if expr.id and expr.id[0].isupper():
                return expr.id
            return None
        if isinstance(expr, ast.Attribute):
            if isinstance(expr.value, ast.Name) and expr.value.id in ("self", "cls") and self.current_class:
                cls_leaf = self.current_class.split(".")[-1]
                return self._class_attr_types.get(cls_leaf, {}).get(expr.attr)
            owner_cls = self._resolve_expr_type(expr.value)
            if owner_cls:
                return self._class_attr_types.get(owner_cls, {}).get(expr.attr)
            return None
        if isinstance(expr, ast.Call):
            ctor_type = _infer_expr_type_name(expr)
            if ctor_type:
                if (
                    isinstance(expr.func, ast.Attribute)
                    and isinstance(expr.func.value, ast.Name)
                ):
                    mod_ref = self._import_aliases.get(expr.func.value.id, expr.func.value.id)
                    if mod_ref.split(".", 1)[0] in sys.stdlib_module_names:
                        self.external_types.add(ctor_type)
                return self._resolve_alias_type(ctor_type)
            if isinstance(expr.func, ast.Name):
                return self._func_return_types.get(expr.func.id)
            if isinstance(expr.func, ast.Attribute):
                recv_cls = self._resolve_expr_type(expr.func.value)
                if recv_cls:
                    return (
                        self._func_return_types.get(f"{recv_cls}.{expr.func.attr}")
                        or self._func_return_types.get(expr.func.attr)
                    )
                return self._func_return_types.get(expr.func.attr)
        return None

    def _bind_target_type(self, target: ast.AST, type_name: str | None) -> None:
        if isinstance(target, ast.Name):
            if type_name:
                self._var_types_stack[-1][target.id] = type_name
            else:
                self._var_types_stack[-1].pop(target.id, None)
            if (
                type_name
                and self.current_class
                and len(self._var_types_stack) == 1
            ):
                cls_leaf = self.current_class.split(".")[-1]
                self._class_attr_types.setdefault(cls_leaf, {})[target.id] = type_name
        elif (
            isinstance(target, ast.Attribute)
            and isinstance(target.value, ast.Name)
            and target.value.id in ("self", "cls")
            and self.current_class
        ):
            cls_leaf = self.current_class.split(".")[-1]
            attr_map = self._class_attr_types.setdefault(cls_leaf, {})
            if type_name:
                attr_map[target.attr] = type_name
            else:
                attr_map.pop(target.attr, None)

    def _extract_signature(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> str:
        start = max(0, node.lineno - 1)
        # Scan until colon or up to 5 lines
        sig_lines: list[str] = []
        for line in self.source_lines[start : min(len(self.source_lines), start + 8)]:
            sig_lines.append(line.strip())
            if line.rstrip().endswith(":"):
                break
        return " ".join(sig_lines)

    def _extract_decorators(self, decorator_list: list[ast.expr]) -> list[str]:
        decs: list[str] = []
        for d in decorator_list:
            if isinstance(d, ast.Name):
                decs.append(d.id)
            elif isinstance(d, ast.Attribute):
                decs.append(f"{_get_call_name(d.value) or ''}.{d.attr}")
            elif isinstance(d, ast.Call):
                name = _get_call_name(d.func)
                if name:
                    decs.append(name)
        return decs

    def _extract_params(self, args: ast.arguments) -> tuple[list[str], dict[str, str]]:
        params: list[str] = []
        defaults: dict[str, str] = {}

        # Positional / keyword args
        num_defaults = len(args.defaults)
        non_default_count = len(args.args) - num_defaults

        for i, a in enumerate(args.args):
            params.append(a.arg)
            if i >= non_default_count:
                def_idx = i - non_default_count
                try:
                    defaults[a.arg] = ast.unparse(args.defaults[def_idx])
                except Exception:
                    defaults[a.arg] = "..."

        for a, d in zip(args.kwonlyargs, args.kw_defaults):
            params.append(a.arg)
            if d is not None:
                try:
                    defaults[a.arg] = ast.unparse(d)
                except Exception:
                    defaults[a.arg] = "..."

        if args.vararg:
            params.append(f"*{args.vararg.arg}")
        if args.kwarg:
            params.append(f"**{args.kwarg.arg}")

        return params, defaults

    def _prescan_class_attrs(self, cls_node: ast.ClassDef, cls_leaf: str) -> None:
        """Pre-collect class annotations and self/cls attribute types across all methods."""
        attr_map = self._class_attr_types.setdefault(cls_leaf, {})
        attr_map.setdefault("self", cls_leaf)
        attr_map.setdefault("cls", cls_leaf)

        # Class body type annotations / direct assignments
        for stmt in cls_node.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                t = self._resolve_alias_type(_extract_annotation_type_name(stmt.annotation))
                if t:
                    attr_map.setdefault(stmt.target.id, t)
            elif isinstance(stmt, ast.Assign):
                t = self._resolve_expr_type(stmt.value)
                if t:
                    for tgt in stmt.targets:
                        if isinstance(tgt, ast.Name):
                            attr_map.setdefault(tgt.id, t)

        # Method bodies (prioritize __init__ / setUp / __post_init__ first)
        method_nodes = [
            stmt
            for stmt in cls_node.body
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        priority = {"__init__": 0, "__post_init__": 1, "setUp": 2, "asyncSetUp": 3}
        method_nodes.sort(key=lambda m: priority.get(m.name, 10))

        for mnode in method_nodes:
            method_locals: dict[str, str] = {"self": cls_leaf, "cls": cls_leaf}
            for arg in [*getattr(mnode.args, "posonlyargs", []), *mnode.args.args, *mnode.args.kwonlyargs]:
                ann_t = self._resolve_alias_type(_extract_annotation_type_name(arg.annotation))
                if ann_t:
                    method_locals[arg.arg] = ann_t
            self._var_types_stack.append(method_locals)
            try:
                stack: list[ast.AST] = list(mnode.body)
                while stack:
                    sub = stack.pop()
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        continue
                    if isinstance(sub, ast.AnnAssign):
                        ann_t = self._resolve_alias_type(_extract_annotation_type_name(sub.annotation))
                        val_t = self._resolve_expr_type(sub.value)
                        resolved_t = ann_t or val_t
                        if (
                            resolved_t
                            and isinstance(sub.target, ast.Attribute)
                            and isinstance(sub.target.value, ast.Name)
                            and sub.target.value.id in ("self", "cls")
                        ):
                            attr_map.setdefault(sub.target.attr, resolved_t)
                        elif resolved_t and isinstance(sub.target, ast.Name):
                            method_locals.setdefault(sub.target.id, resolved_t)
                    elif isinstance(sub, ast.Assign):
                        val_t = self._resolve_expr_type(sub.value)
                        if val_t:
                            for tgt in sub.targets:
                                if (
                                    isinstance(tgt, ast.Attribute)
                                    and isinstance(tgt.value, ast.Name)
                                    and tgt.value.id in ("self", "cls")
                                ):
                                    attr_map.setdefault(tgt.attr, val_t)
                                elif isinstance(tgt, ast.Name):
                                    method_locals.setdefault(tgt.id, val_t)
                    else:
                        stack.extend(ast.iter_child_nodes(sub))
            finally:
                self._var_types_stack.pop()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        name = node.name
        is_local = any(
            s.kind in (SymbolKind.FUNCTION, SymbolKind.ASYNC_FUNCTION)
            for s in self.scope_stack
        )
        if is_local and self.scope_stack:
            full_name = f"{self.scope_stack[-1].name}.<locals>.{name}"
        elif self.current_class:
            full_name = f"{self.current_class}.{name}"
        else:
            full_name = name

        doc = ast.get_docstring(node)
        sig = self._extract_signature(node)
        decs = self._extract_decorators(node.decorator_list)
        bases: list[str] = []
        for base in node.bases:
            bname = _get_call_name(base)
            if bname:
                resolved_b = self._resolve_alias_type(bname)
                if resolved_b:
                    bases.append(resolved_b)

        sym = SymbolDef(
            name=full_name,
            kind=SymbolKind.CLASS,
            line_start=node.lineno,
            line_end=getattr(node, "end_lineno", node.lineno),
            signature=sig,
            docstring=doc,
            decorators=decs,
            is_local=is_local,
            bases=bases,
        )
        self.definitions[full_name] = sym

        prev_class = self.current_class
        prev_sym = self.current_symbol
        self.current_class = full_name
        self.current_symbol = sym
        self.scope_stack.append(sym)
        self._prescan_class_attrs(node, full_name.split(".")[-1])

        self.generic_visit(node)

        self.scope_stack.pop()
        self.current_class = prev_class
        self.current_symbol = prev_sym

    def _visit_func(self, node: ast.FunctionDef | ast.AsyncFunctionDef, is_async: bool) -> None:
        name = node.name
        is_local = any(
            s.kind in (SymbolKind.FUNCTION, SymbolKind.ASYNC_FUNCTION)
            for s in self.scope_stack
        )
        if self.scope_stack and (
            is_local or self.scope_stack[-1].kind in (SymbolKind.FUNCTION, SymbolKind.ASYNC_FUNCTION)
        ):
            full_name = f"{self.scope_stack[-1].name}.<locals>.{name}"
            is_local = True
            kind = SymbolKind.ASYNC_FUNCTION if is_async else SymbolKind.FUNCTION
        elif self.current_class:
            full_name = f"{self.current_class}.{name}"
            kind = SymbolKind.METHOD
        else:
            full_name = name
            kind = SymbolKind.ASYNC_FUNCTION if is_async else SymbolKind.FUNCTION

        doc = ast.get_docstring(node)
        sig = self._extract_signature(node)
        decs = self._extract_decorators(node.decorator_list)
        params, defaults = self._extract_params(node.args)

        ret_annot: str | None = None
        if node.returns:
            try:
                ret_annot = ast.unparse(node.returns)
            except Exception:
                ret_annot = None
            ret_cls = self._resolve_alias_type(_extract_annotation_type_name(node.returns))
            if ret_cls:
                self._func_return_types[full_name] = ret_cls
                self._func_return_types.setdefault(node.name, ret_cls)

        sym = SymbolDef(
            name=full_name,
            kind=kind,
            line_start=node.lineno,
            line_end=getattr(node, "end_lineno", node.lineno),
            signature=sig,
            docstring=doc,
            decorators=decs,
            parameters=params,
            param_defaults=defaults,
            return_annotation=ret_annot,
            is_local=is_local,
        )
        self.definitions[full_name] = sym

        prev_sym = self.current_symbol
        self.current_symbol = sym
        self.scope_stack.append(sym)
        local_vars: dict[str, str] = {}
        if self.current_class:
            cls_leaf = self.current_class.split(".")[-1]
            local_vars["self"] = cls_leaf
            local_vars["cls"] = cls_leaf
        for arg in [*getattr(node.args, "posonlyargs", []), *node.args.args, *node.args.kwonlyargs]:
            ann_type = self._resolve_alias_type(_extract_annotation_type_name(arg.annotation))
            if ann_type:
                local_vars[arg.arg] = ann_type
        self._var_types_stack.append(local_vars)

        self.generic_visit(node)

        self._var_types_stack.pop()
        self.scope_stack.pop()
        self.current_symbol = prev_sym

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_func(node, is_async=False)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_func(node, is_async=True)

    def visit_Assign(self, node: ast.Assign) -> None:
        inferred = self._resolve_expr_type(node.value)
        for target in node.targets:
            self._bind_target_type(target, inferred)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        inferred = self._resolve_alias_type(
            _extract_annotation_type_name(node.annotation)
        ) or self._resolve_expr_type(node.value)
        self._bind_target_type(node.target, inferred)
        self.generic_visit(node)

    def _visit_with(self, items: list[ast.withitem]) -> None:
        for item in items:
            if item.optional_vars is not None:
                inferred = self._resolve_expr_type(item.context_expr)
                self._bind_target_type(item.optional_vars, inferred)

    def visit_With(self, node: ast.With) -> None:
        self._visit_with(node.items)
        self.generic_visit(node)

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        self._visit_with(node.items)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        call_name = _get_call_name(node.func, preserve_dynamic_receiver=True)
        resolved_name = call_name
        if isinstance(node.func, ast.Attribute):
            inferred_cls = self._resolve_expr_type(node.func.value)
            if inferred_cls:
                resolved_name = f"{inferred_cls}.{node.func.attr}"
            elif isinstance(node.func.value, ast.Name) and node.func.value.id in self._import_aliases:
                alias_target = self._import_aliases[node.func.value.id]
                resolved_name = f"{alias_target}.{node.func.attr}"
        elif isinstance(node.func, ast.Name) and node.func.id in self._import_aliases:
            resolved_name = self._import_aliases[node.func.id]

        if resolved_name:
            if self.current_symbol:
                self.current_symbol.calls.add(resolved_name)
            for sym in self.scope_stack:
                sym.calls.add(resolved_name)
        self.generic_visit(node)


class CodeGraph:
    """In-memory Code & Dependency Graph for Python repositories."""

    DEFAULT_IGNORE_DIRS = {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".tox",
        "dist",
        "build",
        ".adk",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "node_modules",
    }

    def __init__(self, repo_root: Path | str, store: CpgStore | None = None) -> None:
        self.repo_root = Path(repo_root).resolve()
        if store is None:
            # Default: enable CAS storage under the repo-local cache directory
            # (created on demand) so sync_git / analyze_impact hit the cache.
            store = CpgStore(self.repo_root / ".adk" / "cache" / "cpg_cache.db")
        self.store = store
        self.file_index: dict[str, FileAstInfo] = {}
        self.file_cpgs: dict[str, FileCpg] = {}
        # file_path -> set of file_paths that import it
        self.reverse_file_deps: dict[str, set[str]] = {}
        # bare symbol_name -> primary file_path (legacy compat); multi-value index in symbol_to_files
        self.symbol_to_file: dict[str, str] = {}
        self.symbol_to_files: dict[str, list[str]] = {}
        self.qualified_symbol_to_file: dict[str, str] = {}
        self._qualified_aliases: dict[str, str] = {}
        self._file_def_to_qual: dict[tuple[str, str], str] = {}
        # qualified_target_symbol -> set of qualified caller symbol names
        self.reverse_symbol_calls: dict[str, set[str]] = {}
        # qualified_caller_symbol -> set of truly unresolved repository-internal/dynamic called names
        self.unresolved_calls: dict[str, set[str]] = {}
        # qualified_caller_symbol -> set of confirmed builtin / stdlib / third-party calls
        self.external_calls: dict[str, set[str]] = {}
        self._internal_resolved_count: int = 0
        # Source snapshot cache aligned with file_index/file_cpgs ('git' vs 'working_tree')
        self._file_sources: dict[str, str] = {}
        self._snapshot_mode: str = "working_tree"
        # Doc-Code linkage index: doc_rel_path -> referenced code files
        self.doc_to_code_files: dict[str, set[str]] = {}
        self.reverse_doc_deps: dict[str, set[str]] = {}
        # Non-Python resource dependency graph
        self.resource_index: dict[str, ResourceScanResult] = {}
        self.reverse_resource_deps: dict[str, set[str]] = {}
        self._resource_blobs: dict[str, str] = {}

    def close(self) -> None:
        """Close backing CPG store if open."""
        if self.store is not None:
            self.store.close()

    def __enter__(self) -> CodeGraph:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def scan_file_cpg(
        self,
        rel_path: str,
        code: str | None = None,
        blob_oid: str | None = None,
    ) -> tuple[FileAstInfo, FileCpg]:
        """Parse a single python file and extract AST + intra-procedural CFG and DFG.

        Leverages CpgStore CAS cache when blob_oid is provided or computed.
        """
        full_path = self.repo_root / rel_path
        if code is None:
            if not full_path.exists() or not full_path.is_file():
                info = FileAstInfo(file_path=rel_path, syntax_valid=False, syntax_error="文件不存在")
                cpg = FileCpg(file_path=rel_path, blob_oid="", content_hash="", ast_info=info)
                return info, cpg
            try:
                code = full_path.read_text(encoding="utf-8", errors="replace")
                mtime = full_path.stat().st_mtime
            except Exception as e:
                info = FileAstInfo(file_path=rel_path, syntax_valid=False, syntax_error=str(e))
                cpg = FileCpg(file_path=rel_path, blob_oid="", content_hash="", ast_info=info)
                return info, cpg
        else:
            mtime = 0.0

        if not blob_oid:
            blob_oid = compute_git_blob_oid(code)
        self._file_sources[rel_path] = code

        # 1. Check CAS cache in store
        if self.store is not None:
            cached_cpg = self.store.get_blob_cpg(blob_oid, ast_info_cls=FileAstInfo)
            if cached_cpg is not None:
                cached_cpg.file_path = rel_path
                ast_info = cached_cpg.ast_info
                if isinstance(ast_info, FileAstInfo):
                    ast_info.file_path = rel_path
                    ast_info.mtime = mtime
                    return ast_info, cached_cpg

        # 2. Parse AST
        try:
            tree = ast.parse(code, filename=rel_path)
        except SyntaxError as e:
            info = FileAstInfo(
                file_path=rel_path,
                syntax_valid=False,
                syntax_error=f"SyntaxError at line {e.lineno}: {e.msg}",
                mtime=mtime,
            )
            cpg = FileCpg(
                file_path=rel_path,
                blob_oid=blob_oid,
                content_hash=compute_content_hash(code),
                ast_info=info,
            )
            return info, cpg

        source_lines = code.splitlines()
        visitor = SymbolVisitor(source_lines)
        visitor.visit(tree)

        imports: list[str] = []
        internal_imports: list[str] = []

        def _is_type_checking_guard(test: ast.expr) -> bool:
            if isinstance(test, ast.Name):
                return test.id == "TYPE_CHECKING"
            if isinstance(test, ast.Attribute):
                return test.attr == "TYPE_CHECKING"
            return False

        # Find runtime import statements (skip `if TYPE_CHECKING:` blocks; preserve relative dots)
        walk_stack: list[ast.AST] = [tree]
        while walk_stack:
            node = walk_stack.pop()
            if isinstance(node, ast.If) and _is_type_checking_guard(node.test):
                walk_stack.extend(node.orelse)
                continue
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.append(alias.name)
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                dots = "." * int(getattr(node, "level", 0) or 0)
                prefix = f"{dots}{mod}." if mod else dots
                for alias in node.names:
                    if alias.name == "*" and mod:
                        imports.append(f"{dots}{mod}")
                    else:
                        imports.append(f"{prefix}{alias.name}" if prefix else alias.name)
            else:
                walk_stack.extend(ast.iter_child_nodes(node))

        info = FileAstInfo(
            file_path=rel_path,
            imports=imports,
            internal_imports=internal_imports,
            definitions=visitor.definitions,
            syntax_valid=True,
            mtime=mtime,
            endpoints=sorted(visitor.endpoints),
            external_types=sorted(visitor.external_types),
        )

        # 3. Build CFG and DFG
        builder = CpgBuilder(code, file_path=rel_path)
        cfg_nodes, cfg_edges, dfg_edges = builder.build(tree)

        content_hash = compute_content_hash(code)
        cpg = FileCpg(
            file_path=rel_path,
            blob_oid=blob_oid,
            content_hash=content_hash,
            ast_info=info,
            cfg_nodes=cfg_nodes,
            cfg_edges=cfg_edges,
            dfg_edges=dfg_edges,
        )

        # 4. Save to CAS store
        if self.store is not None:
            self.store.put_blob_cpg(blob_oid, rel_path, cpg)

        return info, cpg

    def scan_file(self, rel_path: str, code: str | None = None) -> FileAstInfo:
        """Parse a single python file and extract AST metadata (delegates to scan_file_cpg)."""
        info, cpg = self.scan_file_cpg(rel_path, code=code)
        self.file_cpgs[rel_path] = cpg
        return info

    @staticmethod
    def _path_to_module(rel_path: str) -> tuple[str, str]:
        """Return (short_module, full_dotted_module) for a repository-relative Python path."""
        no_ext = rel_path[:-3] if rel_path.endswith(".py") else rel_path
        dotted = no_ext.replace("/", ".").replace("\\", ".")
        short = dotted[4:] if dotted.startswith("src.") else dotted
        return short, dotted

    _BUILTIN_NAMES: frozenset[str] = frozenset(dir(builtins))
    _CONTAINER_PREFIXES: tuple[str, ...] = ("str.", "bytes.", "list.", "dict.", "set.", "tuple.")
    _GENERIC_UNIMPORTED_METHODS: frozenset[str] = frozenset(
        {
            "get",
            "set",
            "pop",
            "push",
            "append",
            "extend",
            "insert",
            "remove",
            "clear",
            "copy",
            "update",
            "keys",
            "values",
            "items",
            "close",
            "open",
            "read",
            "write",
            "flush",
            "run",
            "main",
            "start",
            "stop",
            "join",
            "split",
            "strip",
            "replace",
            "format",
            "encode",
            "decode",
            "exists",
            "resolve",
            "cleanup",
            "add",
            "discard",
            "sort",
            "reverse",
            "count",
            "index",
            "find",
            "match",
            "search",
            "sub",
            "dump",
            "dumps",
            "load",
            "loads",
            "model_dump",
            "model_dump_json",
            "model_validate",
            "model_validate_json",
            "validate",
        }
    )
    _KNOWN_EXTERNAL_BASE_METHODS: dict[str, frozenset[str]] = {
        "BaseModel": frozenset(
            {
                "model_dump",
                "model_dump_json",
                "model_validate",
                "model_validate_json",
                "model_copy",
                "model_rebuild",
                "dict",
                "json",
                "copy",
                "parse_obj",
                "schema",
            }
        ),
        "TestCase": frozenset(
            {
                "setUp",
                "tearDown",
                "setUpClass",
                "tearDownClass",
                "addCleanup",
                "subTest",
                "fail",
            }
        ),
        "NodeVisitor": frozenset({"visit", "generic_visit"}),
        "NodeTransformer": frozenset({"visit", "generic_visit"}),
        "Exception": frozenset({"with_traceback"}),
    }

    @staticmethod
    def _is_external_call(
        called: str,
        external_import_roots: set[str],
        external_import_leaves: set[str],
        class_bases: dict[str, list[str]],
        repo_symbol_names: dict[str, list[str]],
        external_types: set[str] | None = None,
    ) -> bool:
        """Return True when called unambiguously targets a builtin, stdlib, or external package API."""
        if called.startswith("<expr>."):
            return False
        if called in CodeGraph._BUILTIN_NAMES or called.startswith(CodeGraph._CONTAINER_PREFIXES):
            return True
        if "." in called:
            head, tail = called.split(".", 1)
            leaf_method = called.rsplit(".", 1)[1]
            if head in CodeGraph._BUILTIN_NAMES and not tail:
                return True
            if head in sys.stdlib_module_names:
                return True
            if external_types and head in external_types and head not in repo_symbol_names:
                return True
            if head in external_import_roots or head in external_import_leaves:
                # Guard against shadowing if head is also defined as a repo class
                if head not in repo_symbol_names:
                    return True
            # Inherited method on a repo class subclassing a known/external base (e.g. BaseModel.model_dump)
            if head in class_bases:
                for base in class_bases[head]:
                    if leaf_method in CodeGraph._KNOWN_EXTERNAL_BASE_METHODS.get(base, ()):
                        return True
                    if base not in repo_symbol_names and leaf_method.startswith(("assert", "model_")):
                        return True
        else:
            if called in sys.stdlib_module_names and called not in repo_symbol_names:
                return True
            if called in external_import_leaves and called not in repo_symbol_names:
                return True
        return False

    def get_resolution_metrics(self) -> dict[str, Any]:
        """Return repository-internal call resolution coverage and external call breakdown."""
        internal_resolved = self._internal_resolved_count
        external_ignored = sum(len(v) for v in self.external_calls.values())
        truly_unresolved = sum(len(v) for v in self.unresolved_calls.values())
        internal_total = internal_resolved + truly_unresolved
        rate = (internal_resolved / internal_total) if internal_total > 0 else 1.0
        return {
            "internal_resolved": internal_resolved,
            "external_ignored": external_ignored,
            "truly_unresolved": truly_unresolved,
            "internal_resolution_rate": round(rate, 4),
        }

    def _build_dependencies(
        self,
        *,
        persist_edges: bool = True,
        expected_commit_oid: str | None = None,
    ) -> None:
        """Resolve imports, module-qualified symbols, reverse calls, and non-Python resource links."""
        self.reverse_file_deps.clear()
        self.symbol_to_file.clear()
        self.symbol_to_files.clear()
        self.qualified_symbol_to_file.clear()
        self._qualified_aliases.clear()
        self._file_def_to_qual.clear()
        self.reverse_symbol_calls.clear()
        self.unresolved_calls.clear()
        self.external_calls.clear()
        self.reverse_resource_deps.clear()
        self._internal_resolved_count = 0

        # Build module-qualified symbol table and multi-value bare index
        ambiguous_dot_aliases: set[str] = set()
        class_bases_by_leaf: dict[str, list[str]] = {}
        for rel, info in sorted(self.file_index.items()):
            short_mod, full_mod = self._path_to_module(rel)
            for sym_name, sym_def in info.definitions.items():
                if sym_def.kind == SymbolKind.CLASS and sym_def.bases:
                    class_bases_by_leaf[sym_name.split(".")[-1]] = list(sym_def.bases)

                qual_name = f"{short_mod}:{sym_name}"
                if qual_name in self.qualified_symbol_to_file:
                    qual_name = f"{full_mod}:{sym_name}"
                if qual_name in self.qualified_symbol_to_file:
                    qual_name = f"{rel}:{sym_name}"

                self.qualified_symbol_to_file[qual_name] = rel
                self._file_def_to_qual[(rel, sym_name)] = qual_name
                self.symbol_to_files.setdefault(sym_name, []).append(rel)
                self.symbol_to_file[qual_name] = rel
                self.symbol_to_file[sym_name] = rel

                for alias in (
                    qual_name,
                    f"{short_mod}:{sym_name}",
                    f"{full_mod}:{sym_name}",
                    f"{rel}:{sym_name}",
                ):
                    self._qualified_aliases.setdefault(alias, qual_name)

                for dot_alias in (f"{short_mod}.{sym_name}", f"{full_mod}.{sym_name}"):
                    if dot_alias in self._qualified_aliases and self._qualified_aliases[dot_alias] != qual_name:
                        ambiguous_dot_aliases.add(dot_alias)
                    else:
                        self._qualified_aliases[dot_alias] = qual_name

        for bad_dot in ambiguous_dot_aliases:
            self._qualified_aliases.pop(bad_dot, None)

        # Pre-index all dotted suffixes of definitions in O(D) to eliminate O(C * D) scans
        method_suffix_index: dict[str, list[str]] = {}
        for (_f_rel, b_sym), q_key in self._file_def_to_qual.items():
            if "." not in b_sym:
                continue
            parts = b_sym.split(".")
            for idx in range(1, len(parts)):
                suffix = ".".join(parts[idx:])
                method_suffix_index.setdefault(suffix, []).append(q_key)

        # Build module-to-file resolver map (including package __init__.py entries)
        module_to_file: dict[str, str] = {}
        for rel in sorted(self.file_index.keys()):
            short_mod, full_mod = self._path_to_module(rel)
            module_to_file[full_mod] = rel
            module_to_file[short_mod] = rel
            if rel.endswith("/__init__.py") or rel == "__init__.py":
                for mod_variant in (full_mod, short_mod):
                    if mod_variant.endswith(".__init__"):
                        pkg_name = mod_variant[: -len(".__init__")]
                        if pkg_name:
                            module_to_file.setdefault(pkg_name, rel)

        # Resolve imports and build reverse dependencies
        for rel, info in sorted(self.file_index.items()):
            info.internal_imports.clear()
            internal_import_set: set[str] = set()
            external_import_roots: set[str] = set()
            external_import_leaves: set[str] = set()
            _, full_mod = self._path_to_module(rel)
            pkg_parts = full_mod.split(".")[:-1]
            for imp in info.imports:
                candidates: list[str] = []
                if imp.startswith("."):
                    level = len(imp) - len(imp.lstrip("."))
                    rest = imp[level:]
                    up = level - 1
                    if up <= len(pkg_parts):
                        base_parts = pkg_parts[:-up] if up > 0 else list(pkg_parts)
                        resolved_parts = [*base_parts, *([rest] if rest else [])]
                        if resolved_parts:
                            candidates.append(".".join(resolved_parts))
                else:
                    candidates.append(imp)

                matched_file: str | None = None
                for cand in candidates:
                    if cand in module_to_file:
                        matched_file = module_to_file[cand]
                        break
                    parts = cand.split(".")
                    for i in range(len(parts) - 1, 0, -1):
                        prefix = ".".join(parts[:i])
                        if prefix in module_to_file:
                            matched_file = module_to_file[prefix]
                            break
                    if matched_file:
                        break

                if matched_file and matched_file != rel:
                    if matched_file not in internal_import_set:
                        info.internal_imports.append(matched_file)
                        internal_import_set.add(matched_file)
                    self.reverse_file_deps.setdefault(matched_file, set()).add(rel)
                elif not imp.startswith("."):
                    root_mod = imp.split(".", 1)[0]
                    leaf_sym = imp.rsplit(".", 1)[-1]
                    external_import_roots.add(root_mod)
                    external_import_leaves.add(leaf_sym)

            # Build reverse symbol calls with O(1) lookups & external noise isolation
            for sym_name, sym in info.definitions.items():
                caller_qual = self._file_def_to_qual[(rel, sym_name)]
                for called in sym.calls:
                    target_qual: str | None = None

                    if called in info.definitions:
                        target_qual = self._file_def_to_qual[(rel, called)]
                    else:
                        local_matches = [s for s in info.definitions if s.endswith(f".{called}")]
                        if len(local_matches) == 1:
                            target_qual = self._file_def_to_qual[(rel, local_matches[0])]

                    if target_qual is None and not called.startswith("<expr>.") and not called.startswith(self._CONTAINER_PREFIXES):
                        global_files = self.symbol_to_files.get(called)
                        if global_files and len(global_files) == 1:
                            target_qual = self._file_def_to_qual[(global_files[0], called)]
                        elif global_files and len(global_files) > 1 and "." in called:
                            imported_candidates = [f for f in global_files if f in internal_import_set]
                            if len(imported_candidates) == 1:
                                target_qual = self._file_def_to_qual[(imported_candidates[0], called)]
                        elif not global_files:
                            suffix_matches = method_suffix_index.get(called, ())
                            if len(suffix_matches) == 1:
                                cand_qual = suffix_matches[0]
                                cand_file = self.qualified_symbol_to_file.get(cand_qual, "")
                                leaf_method = called.rsplit(".", 1)[-1]
                                if cand_file in internal_import_set or (
                                    "." in called and leaf_method not in self._GENERIC_UNIMPORTED_METHODS
                                ) or (
                                    "." not in called
                                    and called not in self._GENERIC_UNIMPORTED_METHODS
                                    and called not in self._BUILTIN_NAMES
                                ):
                                    target_qual = cand_qual

                    if target_qual is not None:
                        callers_set = self.reverse_symbol_calls.setdefault(target_qual, set())
                        if caller_qual not in callers_set:
                            callers_set.add(caller_qual)
                            self._internal_resolved_count += 1
                    elif self._is_external_call(
                        called,
                        external_import_roots,
                        external_import_leaves,
                        class_bases_by_leaf,
                        self.symbol_to_files,
                        set(info.external_types),
                    ):
                        self.external_calls.setdefault(caller_qual, set()).add(called)
                    else:
                        self.unresolved_calls.setdefault(caller_qual, set()).add(called)

        # Build endpoint-to-production-Python-file map (e.g., '/api/status' -> dashboard.py)
        endpoint_to_py_files: dict[str, set[str]] = {}
        for rel, info in self.file_index.items():
            if self._is_test_rel_path(rel):
                continue
            for ep in info.endpoints:
                ep_norm = ep.split("?", 1)[0].rstrip("/")
                if ep_norm:
                    endpoint_to_py_files.setdefault(ep_norm, set()).add(rel)

        # Resolve non-Python resource edges (TOML/JSON/YAML/HTML/JS/TS -> repo files/symbols/endpoints)
        for res_path, res_scan in sorted(self.resource_index.items()):
            for ref_p in res_scan.referenced_paths:
                if ref_p != res_path:
                    self.reverse_resource_deps.setdefault(ref_p, set()).add(res_path)
            for ref_sym in res_scan.referenced_symbols:
                target_py: str | None = None
                if ref_sym in self._qualified_aliases:
                    qual = self._qualified_aliases[ref_sym]
                    target_py = self.qualified_symbol_to_file.get(qual)
                else:
                    mod_part = ref_sym.split(":", 1)[0]
                    target_py = module_to_file.get(mod_part)
                if target_py and target_py != res_path:
                    self.reverse_resource_deps.setdefault(target_py, set()).add(res_path)
            for ep in res_scan.exposed_endpoints:
                ep_norm = ep.split("?", 1)[0].rstrip("/")
                for py_handler in endpoint_to_py_files.get(ep_norm, ()):
                    if py_handler != res_path:
                        self.reverse_resource_deps.setdefault(py_handler, set()).add(res_path)

        # Persist resolved IMPORT / CALL edges to CAS CpgStore when active
        if self.store is not None and persist_edges and self.file_cpgs:
            if expected_commit_oid and self.store.get_last_edges_commit() == expected_commit_oid:
                return

            persisted_edges: list[CpgEdge] = []
            active_blobs: set[str] = set()
            file_blobs: dict[str, str] = {}
            for rel, cpg in self.file_cpgs.items():
                blob = getattr(cpg, "blob_oid", "") or ""
                if not blob and rel in self._file_sources:
                    blob = compute_git_blob_oid(self._file_sources[rel])
                file_blobs[rel] = blob
                if blob:
                    active_blobs.add(blob)

            for rel, info in sorted(self.file_index.items()):
                src_blob = file_blobs.get(rel, "")
                for imp_file in info.internal_imports:
                    persisted_edges.append(
                        CpgEdge(
                            source_symbol=rel,
                            target_symbol=imp_file,
                            edge_kind="IMPORT",
                            source_blob=src_blob,
                        )
                    )
            for target_qual, callers in sorted(self.reverse_symbol_calls.items()):
                for caller_qual in sorted(callers):
                    caller_file = self.qualified_symbol_to_file.get(caller_qual) or ""
                    src_blob = file_blobs.get(caller_file, "")
                    persisted_edges.append(
                        CpgEdge(
                            source_symbol=caller_qual,
                            target_symbol=target_qual,
                            edge_kind="CALL",
                            source_blob=src_blob,
                        )
                    )
            self.store.replace_repo_edges(persisted_edges, active_blobs)
            self.store.set_last_edges_commit(expected_commit_oid)

    def _should_ignore_rel_path(
        self,
        rel_path: str,
        *,
        git_tree_paths: set[str] | None = None,
    ) -> bool:
        """Return True for ignored runtime dirs and generated IDE plugin bundle copies."""
        parts = rel_path.replace("\\", "/").split("/")
        if set(parts).intersection(self.DEFAULT_IGNORE_DIRS):
            return True
        if len(parts) >= 3 and parts[0] == "plugin":
            if git_tree_paths is not None:
                bundle_prefix = f"plugin/{parts[1]}"
                if (
                    f"{bundle_prefix}/plugin.json" in git_tree_paths
                    or any(p.startswith(f"{bundle_prefix}/.codebuddy-plugin/") for p in git_tree_paths)
                ):
                    return True
            else:
                bundle_root = self.repo_root / "plugin" / parts[1]
                if (bundle_root / "plugin.json").is_file() or (bundle_root / ".codebuddy-plugin").is_dir():
                    return True
        return False

    def _is_resource_ignored(self, rel_path: str) -> bool:
        parts = rel_path.replace("\\", "/").split("/")
        return bool(set(parts).intersection(self.DEFAULT_IGNORE_DIRS))

    def index_repo(self, subdirs: list[str] | None = None) -> None:
        """Scan and build code + resource graph across the repository."""
        self.file_index.clear()
        self.file_cpgs.clear()
        self.resource_index.clear()
        self._resource_blobs.clear()
        self._file_sources.clear()
        self._snapshot_mode = "working_tree"

        dirs_to_scan = [self.repo_root / s for s in subdirs] if subdirs else [self.repo_root]

        py_files: list[Path] = []
        res_files: list[tuple[str, Path]] = []
        for d in dirs_to_scan:
            if not d.exists():
                continue
            for root, dirs, files in os.walk(d):
                dirs[:] = [name for name in dirs if name not in self.DEFAULT_IGNORE_DIRS]
                for file in files:
                    p = Path(root) / file
                    try:
                        rel_check = p.resolve().relative_to(self.repo_root).as_posix()
                    except ValueError:
                        rel_check = p.as_posix()
                    if file.endswith(".py"):
                        if not self._should_ignore_rel_path(rel_check):
                            py_files.append(p)
                    elif is_scannable_resource(rel_check) and not self._is_resource_ignored(rel_check):
                        res_files.append((rel_check, p))

        # 1. Parse Python files
        for p in py_files:
            try:
                rel = p.resolve().relative_to(self.repo_root).as_posix()
            except ValueError:
                rel = p.as_posix()
            info, cpg = self.scan_file_cpg(rel)
            self.file_index[rel] = info
            self.file_cpgs[rel] = cpg

        # 2. Scan non-Python resources
        all_indexed_paths = set(self.file_index.keys()) | {rel for rel, _ in res_files}
        for rel, p in res_files:
            try:
                content = p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            scan = scan_resource_file(rel, content, all_indexed_paths)
            if scan is not None:
                self.resource_index[rel] = scan
                self._resource_blobs[rel] = compute_git_blob_oid(content)

        # 3. Build dependency relationships
        self._build_dependencies()

    def _sync_git_baseline(
        self,
        commit_sha: str | None = None,
        *,
        rebuild_deps: bool = True,
        persist_edges: bool = True,
    ) -> dict[str, int]:
        """Internal Git-backed CAS sync allowing working-tree callers to defer dependency rebuilds."""
        import subprocess

        run_kwargs: dict[str, Any] = (
            {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
        )

        # 0. Guard: repo_root must be a git repository root (i.e. contain .git).
        if not (self.repo_root / ".git").exists():
            self.index_repo()
            return {"parsed_files": len(self.file_index), "cached_hits": 0, "total_files": len(self.file_index)}

        # 1. Resolve commit SHA
        if not commit_sha:
            try:
                res = subprocess.run(
                    ["git", "rev-parse", "HEAD"],
                    cwd=str(self.repo_root),
                    capture_output=True,
                    check=True,
                    **run_kwargs,
                )
                commit_sha = res.stdout.decode("ascii").strip()
            except Exception:
                self.index_repo()
                return {"parsed_files": len(self.file_index), "cached_hits": 0, "total_files": len(self.file_index)}

        # 2. Load commit snapshot from CAS if present, otherwise run git ls-tree -r -z <commit_sha>
        self._snapshot_mode = "git"
        parsed_files = 0
        cached_hits = 0
        cached_snapshot = self.store.get_commit_snapshot(commit_sha)
        if cached_snapshot is not None:
            current_tree_blobs = dict(cached_snapshot)
            current_repo_files = set(cached_snapshot.keys())
            current_resource_blobs = dict(self.store.get_commit_resource_snapshot(commit_sha) or {})
        else:
            try:
                res = subprocess.run(
                    ["git", "ls-tree", "-r", "-z", commit_sha],
                    cwd=str(self.repo_root),
                    capture_output=True,
                    check=True,
                    **run_kwargs,
                )
                raw_output = res.stdout
            except Exception:
                self.index_repo()
                return {"parsed_files": len(self.file_index), "cached_hits": 0, "total_files": len(self.file_index)}

            all_tree_paths: set[str] = set()
            parsed_entries: list[tuple[str, str]] = []
            resource_entries: list[tuple[str, str]] = []
            for entry in raw_output.split(b"\0"):
                if not entry:
                    continue
                try:
                    meta, path_bytes = entry.split(b"\t", 1)
                    rel_path = path_bytes.decode("utf-8", errors="replace").replace("\\", "/")
                    parts = meta.split(b" ")
                    if len(parts) >= 3 and parts[1] == b"blob":
                        blob_oid = parts[2].decode("ascii")
                    else:
                        continue
                except Exception:
                    continue
                all_tree_paths.add(rel_path)
                if rel_path.endswith(".py"):
                    parsed_entries.append((rel_path, blob_oid))
                elif is_scannable_resource(rel_path):
                    resource_entries.append((rel_path, blob_oid))

            current_tree_blobs = {}
            current_repo_files = set()
            for rel_path, blob_oid in parsed_entries:
                if self._should_ignore_rel_path(rel_path, git_tree_paths=all_tree_paths):
                    continue
                current_repo_files.add(rel_path)
                current_tree_blobs[rel_path] = blob_oid

            current_resource_blobs = {}
            for rel_path, blob_oid in resource_entries:
                if self._is_resource_ignored(rel_path):
                    continue
                current_resource_blobs[rel_path] = blob_oid

        # 3. Hydrate AST (with lazy CFG/DFG flow) for each tracked Python blob
        for rel_path, blob_oid in current_tree_blobs.items():
            cached_cpg = self.store.get_blob_cpg(blob_oid, ast_info_cls=FileAstInfo, lazy_flow=True)
            if cached_cpg is not None:
                cached_hits += 1
                cached_cpg.file_path = rel_path
                ast_info = cached_cpg.ast_info
                if isinstance(ast_info, FileAstInfo):
                    ast_info.file_path = rel_path
                    self.file_index[rel_path] = ast_info
                self.file_cpgs[rel_path] = cached_cpg
                self._file_sources.pop(rel_path, None)
            else:
                parsed_files += 1
                try:
                    cat_res = subprocess.run(
                        ["git", "cat-file", "-p", blob_oid],
                        cwd=str(self.repo_root),
                        capture_output=True,
                        check=True,
                        **run_kwargs,
                    )
                    code = cat_res.stdout.decode("utf-8", errors="replace")
                except Exception:
                    code = ""

                info, cpg = self.scan_file_cpg(rel_path, code=code, blob_oid=blob_oid)
                self.file_index[rel_path] = info
                self.file_cpgs[rel_path] = cpg

        # 4. Hydrate tracked non-Python resources
        known_repo_files = current_repo_files | set(current_resource_blobs.keys())
        self._resource_blobs = dict(current_resource_blobs)
        for res_path, res_oid in current_resource_blobs.items():
            cached_res = self.store.get_resource_scan(res_oid)
            if cached_res is not None:
                res_obj = ResourceScanResult.from_dict(cached_res)
                res_obj.file_path = res_path
                self.resource_index[res_path] = res_obj
            else:
                try:
                    cat_res = subprocess.run(
                        ["git", "cat-file", "-p", res_oid],
                        cwd=str(self.repo_root),
                        capture_output=True,
                        check=True,
                        **run_kwargs,
                    )
                    res_text = cat_res.stdout.decode("utf-8", errors="replace")
                except Exception:
                    res_text = ""
                res_scan = scan_resource_file(res_path, res_text, known_repo_files)
                if res_scan is not None:
                    self.resource_index[res_path] = res_scan
                    self.store.put_resource_scan(res_oid, res_path, res_scan.to_dict())

        # Remove deleted Python & resource files from index
        for f in [f for f in self.file_index if f not in current_repo_files]:
            self.file_index.pop(f, None)
            self.file_cpgs.pop(f, None)
            self._file_sources.pop(f, None)
        for rf in [rf for rf in self.resource_index if rf not in current_resource_blobs]:
            self.resource_index.pop(rf, None)

        # Save snapshot when newly scanned
        if cached_snapshot is None:
            self.store.put_commit_snapshot(
                commit_sha,
                current_tree_blobs,
                resource_blobs=current_resource_blobs,
            )

        if rebuild_deps:
            self._build_dependencies(persist_edges=persist_edges, expected_commit_oid=commit_sha)

        return {
            "parsed_files": parsed_files,
            "cached_hits": cached_hits,
            "total_files": len(current_repo_files),
        }

    def sync_git(self, commit_sha: str | None = None) -> dict[str, int]:
        """Incrementally synchronize AST and CPG graph with Git repository tree.

        Uses git ls-tree to retrieve exact Git Blob OIDs.
        Unchanged blobs hit the CAS cache (0 AST parsing overhead).
        Only modified or new blobs trigger AST/CFG/DFG extraction.
        """
        return self._sync_git_baseline(commit_sha=commit_sha, rebuild_deps=True, persist_edges=True)

    def sync_working_tree(self) -> dict[str, int]:
        """Synchronize CAS-backed git baseline and overlay uncommitted working-tree edits."""
        import subprocess

        base_stats = self._sync_git_baseline(rebuild_deps=False, persist_edges=False)
        if not (self.repo_root / ".git").exists():
            return base_stats

        run_kwargs: dict[str, Any] = (
            {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
        )
        try:
            status_res = subprocess.run(
                ["git", "status", "--porcelain", "-z", "-uall"],
                cwd=str(self.repo_root),
                capture_output=True,
                check=True,
                **run_kwargs,
            )
        except Exception:
            self.index_repo()
            return {"parsed_files": len(self.file_index), "cached_hits": 0, "total_files": len(self.file_index)}

        tokens = status_res.stdout.split(b"\0")
        dirty_paths: list[str] = []
        idx = 0
        while idx < len(tokens):
            entry = tokens[idx]
            idx += 1
            if not entry or len(entry) < 4:
                continue
            status_code = entry[:2]
            rel_raw = entry[3:].decode("utf-8", errors="replace").replace("\\", "/")
            dirty_paths.append(rel_raw)
            if status_code[:1] in (b"R", b"C") and idx < len(tokens):
                old_raw = tokens[idx].decode("utf-8", errors="replace").replace("\\", "/")
                idx += 1
                dirty_paths.append(old_raw)

        all_repo_paths = set(self.file_index.keys()) | set(self.resource_index.keys()) | set(dirty_paths)
        overlay_updated = 0
        for rel_path in dirty_paths:
            if rel_path.endswith(".py"):
                if self._should_ignore_rel_path(rel_path):
                    continue
                disk_path = self.repo_root / rel_path
                if not disk_path.is_file():
                    self.file_index.pop(rel_path, None)
                    self.file_cpgs.pop(rel_path, None)
                    self._file_sources.pop(rel_path, None)
                    overlay_updated += 1
                    continue
                try:
                    code = disk_path.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    continue
                oid = compute_git_blob_oid(code)
                info, cpg = self.scan_file_cpg(rel_path, code=code, blob_oid=oid)
                self.file_index[rel_path] = info
                self.file_cpgs[rel_path] = cpg
                overlay_updated += 1
            elif is_scannable_resource(rel_path) and not self._is_resource_ignored(rel_path):
                disk_path = self.repo_root / rel_path
                if not disk_path.is_file():
                    self.resource_index.pop(rel_path, None)
                    self._resource_blobs.pop(rel_path, None)
                    overlay_updated += 1
                    continue
                try:
                    content = disk_path.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    continue
                res_scan = scan_resource_file(rel_path, content, all_repo_paths)
                if res_scan is not None:
                    self.resource_index[rel_path] = res_scan
                    self._resource_blobs[rel_path] = compute_git_blob_oid(content)
                    overlay_updated += 1

        self._snapshot_mode = "working_tree"
        if overlay_updated > 0 and self.store is not None:
            self.store.set_last_edges_commit(None)
        self._build_dependencies()
        return {
            **base_stats,
            "working_tree_overlays": overlay_updated,
            "total_files": len(self.file_index),
        }

    def _read_snapshot_source(self, rel_path: str) -> str | None:
        """Read source code matching the active CodeGraph snapshot ('git' or 'working_tree')."""
        if rel_path in self._file_sources:
            return self._file_sources[rel_path]
        if self._snapshot_mode == "git":
            cpg = self.file_cpgs.get(rel_path)
            blob_oid = getattr(cpg, "blob_oid", "") if cpg is not None else ""
            if not blob_oid or not (self.repo_root / ".git").exists():
                return None
            import subprocess
            import sys

            run_kwargs: dict[str, Any] = (
                {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
            )
            try:
                cat_res = subprocess.run(
                    ["git", "cat-file", "-p", blob_oid],
                    cwd=str(self.repo_root),
                    capture_output=True,
                    check=True,
                    **run_kwargs,
                )
                code = cat_res.stdout.decode("utf-8", errors="replace")
                self._file_sources[rel_path] = code
                return code
            except Exception:
                return None

        p = self.repo_root / rel_path
        if not p.is_file():
            return None
        try:
            code = p.read_text(encoding="utf-8", errors="replace")
            self._file_sources[rel_path] = code
            return code
        except Exception:
            return None

    def trace_data_flow(
        self,
        source_var: str,
        target_var: str,
        rel_path: str | None = None,
    ) -> list[DfgEdge]:
        """Find data flow path (chain of DfgEdges) from source_var to target_var."""
        cpgs_to_check = [self.file_cpgs[rel_path]] if rel_path and rel_path in self.file_cpgs else list(self.file_cpgs.values())
        for cpg in cpgs_to_check:
            adj: dict[str, list[DfgEdge]] = {}
            for edge in cpg.dfg_edges:
                adj.setdefault(edge.source_var, []).append(edge)

            queue: list[tuple[str, list[DfgEdge]]] = [(source_var, [])]
            visited = {source_var}
            while queue:
                curr, path = queue.pop(0)
                matched_call = (
                    curr.startswith("call:")
                    and curr[5:].split("@", 1)[0] == target_var
                )
                if path and (curr == target_var or matched_call):
                    return path
                if source_var == target_var and curr == target_var:
                    return path
                for edge in adj.get(curr, []):
                    nxt = edge.target_var
                    if nxt not in visited:
                        visited.add(nxt)
                        queue.append((nxt, path + [edge]))
        return []

    def _expand_class_methods(
        self,
        file_rel: str,
        qual_sym: str,
        matched_symbols: set[str],
    ) -> None:
        """When qual_sym identifies a class, include its member methods in matched_symbols."""
        info = self.file_index.get(file_rel)
        if not info:
            return
        bare_sym = qual_sym.split(":", 1)[1] if ":" in qual_sym else qual_sym
        sym_def = info.definitions.get(bare_sym)
        if sym_def is None or sym_def.kind != SymbolKind.CLASS:
            return
        prefix = f"{bare_sym}."
        for member_name in info.definitions:
            if member_name.startswith(prefix):
                member_qual = self._file_def_to_qual.get((file_rel, member_name))
                if member_qual:
                    matched_symbols.add(member_qual)

    def resolve_changed_symbols_from_diff(
        self,
        target_paths: list[str] | None = None,
        *,
        base_ref: str = "HEAD",
    ) -> dict[str, list[tuple[int, int]]]:
        """Parse `git diff -U0` hunk line ranges per modified Python file."""
        import subprocess

        if not (self.repo_root / ".git").exists():
            return {}
        run_kwargs: dict[str, Any] = (
            {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
        )
        try:
            if target_paths:
                res = subprocess.run(
                    ["git", "diff", "-U0", base_ref, "--", *target_paths],
                    cwd=str(self.repo_root),
                    capture_output=True,
                    check=True,
                    **run_kwargs,
                )
            else:
                res = subprocess.run(
                    ["git", "diff", "-U0", base_ref],
                    cwd=str(self.repo_root),
                    capture_output=True,
                    check=True,
                    **run_kwargs,
                )
            diff_text = res.stdout.decode("utf-8", errors="replace")
        except Exception:
            return {}

        hunks: dict[str, list[tuple[int, int]]] = {}
        cur_file: str | None = None
        hunk_re = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
        for line in diff_text.splitlines():
            if line.startswith("+++ "):
                raw_path = line[4:].strip()
                if raw_path == "/dev/null":
                    cur_file = None
                else:
                    cur_file = raw_path[2:] if raw_path.startswith("b/") else raw_path
                    cur_file = cur_file.replace("\\", "/")
            elif cur_file and line.startswith("@@ "):
                m = hunk_re.match(line)
                if m:
                    start = int(m.group(1))
                    count = int(m.group(2)) if m.group(2) is not None else 1
                    end = start + max(0, count - 1)
                    hunks.setdefault(cur_file, []).append((start, end))
        return hunks

    @staticmethod
    def _is_test_rel_path(rel_path: str) -> bool:
        fname = Path(rel_path).name
        return (
            rel_path.startswith("tests/")
            or "/tests/" in rel_path
            or fname.startswith("test_")
            or fname.endswith("_test.py")
        )

    def _narrow_file_symbols_by_lines(
        self,
        rel_path: str,
        line_ranges: list[tuple[int, int]],
    ) -> list[str]:
        """Map changed line ranges in rel_path to innermost enclosing SymbolDef names."""
        info = self.file_index.get(rel_path)
        if not info or not line_ranges:
            return []

        hit_syms: list[tuple[str, SymbolDef]] = []
        for sym_name, sym_def in info.definitions.items():
            if any(sym_def.line_start <= end and sym_def.line_end >= start for start, end in line_ranges):
                hit_syms.append((sym_name, sym_def))
        if not hit_syms:
            return []

        # Prefer methods/functions over enclosing classes when hunks touch specific methods
        non_class_hits = [(n, d) for n, d in hit_syms if d.kind != SymbolKind.CLASS]
        selected = non_class_hits if non_class_hits else hit_syms
        return [name for name, _ in selected]

    def analyze_impact(
        self,
        target_paths_or_symbols: list[str],
        *,
        changed_lines: dict[str, list[tuple[int, int]]] | None = None,
        auto_narrow_from_git: bool = False,
    ) -> ImpactReport:
        """Compute the blast radius / impacted files, callers, tests, docs, and resources."""
        if not self.file_index and not self.resource_index:
            if self.store is not None:
                self.sync_git()
            else:
                self.index_repo()

        matched_files: set[str] = set()
        explicit_files: set[str] = set()
        matched_resources: set[str] = set()
        matched_symbols: set[str] = set()
        ambiguous_symbols: dict[str, list[str]] = {}

        for item in target_paths_or_symbols:
            clean = item.strip().replace("\\", "/")
            if clean in self.file_index:
                matched_files.add(clean)
                explicit_files.add(clean)
            elif clean in self.resource_index:
                matched_resources.add(clean)
            elif (self.repo_root / clean).resolve() in [self.repo_root / f for f in self.file_index]:
                matched_files.add(clean)
                explicit_files.add(clean)
            else:
                matching_files = [f for f in self.file_index if f == clean or f.endswith(f"/{clean}")]
                if matching_files:
                    matched_files.update(matching_files)
                    explicit_files.update(matching_files)
                elif any(r == clean or r.endswith(f"/{clean}") for r in self.resource_index):
                    matched_resources.update(
                        r for r in self.resource_index if r == clean or r.endswith(f"/{clean}")
                    )
                elif clean in self._qualified_aliases:
                    qual_sym = self._qualified_aliases[clean]
                    matched_symbols.add(qual_sym)
                    f_rel = self.qualified_symbol_to_file[qual_sym]
                    matched_files.add(f_rel)
                    self._expand_class_methods(f_rel, qual_sym, matched_symbols)
                elif clean in self.symbol_to_files:
                    def_files = sorted(self.symbol_to_files[clean])
                    if len(def_files) > 1:
                        ambiguous_symbols[clean] = def_files
                    for f_rel in def_files:
                        matched_files.add(f_rel)
                        qual_sym = self._file_def_to_qual.get((f_rel, clean))
                        if qual_sym:
                            matched_symbols.add(qual_sym)
                            self._expand_class_methods(f_rel, qual_sym, matched_symbols)

        # Diff hunk / line-range symbol narrowing for hub modules
        effective_ranges: dict[str, list[tuple[int, int]]] = dict(changed_lines or {})
        if auto_narrow_from_git and explicit_files:
            git_ranges = self.resolve_changed_symbols_from_diff(sorted(explicit_files))
            for fp, ranges in git_ranges.items():
                effective_ranges.setdefault(fp, ranges)

        narrowed_files: set[str] = set()
        for f in explicit_files:
            if f in effective_ranges and effective_ranges[f]:
                narrow_syms = self._narrow_file_symbols_by_lines(f, effective_ranges[f])
                if narrow_syms:
                    narrowed_files.add(f)
                    for sym_name in narrow_syms:
                        qual_sym = self._file_def_to_qual.get((f, sym_name))
                        if qual_sym:
                            matched_symbols.add(qual_sym)
                            self._expand_class_methods(f, qual_sym, matched_symbols)

        # Find impacted files via imports (1-hop and 2-hop)
        impacted_files: set[str] = set(matched_files)
        direct_dependents: set[str] = set()

        for f in matched_files:
            deps = self.reverse_file_deps.get(f, set())
            direct_dependents.update(deps)
            impacted_files.update(deps)

        for d in direct_dependents:
            impacted_files.update(self.reverse_file_deps.get(d, set()))

        # Find impacted callers via reverse symbol calls
        impacted_callers: set[str] = set()
        for sym in matched_symbols:
            callers = self.reverse_symbol_calls.get(sym, set())
            impacted_callers.update(callers)
            for c in callers:
                c_file = self.qualified_symbol_to_file.get(c) or self.symbol_to_file.get(c)
                if c_file:
                    impacted_files.add(c_file)

        # Expand all symbols ONLY for explicit files that were NOT narrowed by line ranges
        un_narrowed_explicit = explicit_files - narrowed_files
        for f in un_narrowed_explicit:
            info = self.file_index.get(f)
            if info:
                for sym_name in info.definitions:
                    qual_sym = self._file_def_to_qual.get((f, sym_name))
                    if not qual_sym:
                        continue
                    callers = self.reverse_symbol_calls.get(qual_sym, set())
                    impacted_callers.update(callers)
                    for c in callers:
                        c_file = self.qualified_symbol_to_file.get(c) or self.symbol_to_file.get(c)
                        if c_file:
                            impacted_files.add(c_file)

        caller_files: set[str] = {
            c_file
            for c in impacted_callers
            if (c_file := self.qualified_symbol_to_file.get(c) or self.symbol_to_file.get(c))
        }

        # Classify into production files and test files
        production_files: list[str] = []
        test_files: list[str] = []

        for f in sorted(impacted_files):
            if self._is_test_rel_path(f):
                test_files.append(f)
            else:
                production_files.append(f)

        # Suggested allowed_paths (N7 compatibility): targets + all 1-hop & 2-hop impacted files + tests
        suggested_allowed = sorted(list(matched_files | set(production_files) | set(test_files)))

        # Focused allowed_paths: exclude unrelated 2-hop fanout and (when narrowed) import-only modules
        focused_candidates = set(matched_files) | caller_files
        if un_narrowed_explicit:
            un_narrowed_deps = {
                dep
                for uf in un_narrowed_explicit
                for dep in self.reverse_file_deps.get(uf, set())
            }
            focused_candidates |= (un_narrowed_deps & set(impacted_files))
        focused_allowed = sorted(focused_candidates)
        focused_production = [f for f in focused_allowed if not self._is_test_rel_path(f)]
        focused_tests = [f for f in focused_allowed if self._is_test_rel_path(f)]

        # Upstream dependencies: repo-internal modules imported by matched_files (read-only contract context)
        upstream_dependencies = sorted(
            {
                imp
                for f in matched_files
                if f in self.file_index
                for imp in self.file_index[f].internal_imports
                if imp not in matched_files
            }
        )

        # Surface active OKF / repo documentation impacted by matched files or 1-hop dependents
        self.index_docs()
        doc_scope_files = matched_files | direct_dependents | caller_files | matched_resources
        impacted_docs = sorted(
            {
                doc_path
                for f in doc_scope_files
                for doc_path in self.reverse_doc_deps.get(f, set())
            }
        )

        # Transitive non-Python resource dependents (JSON/TOML/YAML/HTML/JS/TS)
        resource_queue: list[str] = sorted(matched_files | caller_files | matched_resources)
        visited_resources: set[str] = set(resource_queue)
        impacted_resources_set: set[str] = set()
        while resource_queue:
            cur_node = resource_queue.pop(0)
            for res_dep in sorted(self.reverse_resource_deps.get(cur_node, set())):
                if res_dep not in matched_resources:
                    impacted_resources_set.add(res_dep)
                if res_dep not in visited_resources:
                    visited_resources.add(res_dep)
                    resource_queue.append(res_dep)
        impacted_resources = sorted(impacted_resources_set)

        summary = (
            f"目标路径包含 {len(matched_files)} 个核心文件与 {len(matched_symbols)} 个符号；"
            f"AST 分析共检测到 {len(production_files)} 个关联生产文件与 {len(test_files)} 个受影响测试套件，"
            f"识别出 {len(impacted_callers)} 个直接调用点。"
        )

        return ImpactReport(
            target_paths=list(target_paths_or_symbols),
            impacted_production_files=production_files,
            impacted_test_files=test_files,
            suggested_allowed_paths=suggested_allowed,
            focused_allowed_paths=focused_allowed,
            focused_production_paths=focused_production,
            focused_test_paths=focused_tests,
            upstream_dependencies=upstream_dependencies,
            impacted_callers=sorted(list(impacted_callers)),
            impacted_docs=impacted_docs,
            impacted_resources=impacted_resources,
            summary=summary,
            ambiguous_symbols=ambiguous_symbols,
        )

    def _module_stems(self) -> dict[str, str]:
        """Map module stems and dotted module names to indexed Python file paths."""
        stems: dict[str, str] = {}
        for rel in self.file_index:
            short_mod, full_mod = self._path_to_module(rel)
            stems[short_mod] = rel
            stems[full_mod] = rel
            stems.setdefault(Path(rel).stem, rel)
        return stems

    def is_known_owner(self, owner: str) -> bool:
        """Return True if owner names a known top-level class or Python module in the indexed repo."""
        if not owner:
            return False
        if owner in self.symbol_to_files:
            return True
        if owner in self._module_stems():
            return True
        return False

    def _class_has_attribute(self, file_rel: str, class_name: str, attr_name: str) -> bool:
        """Inspect AST of class_name in file_rel for fields, methods, and self assignments."""
        code = self._read_snapshot_source(file_rel)
        if not code:
            return False
        try:
            tree = ast.parse(code, filename=file_rel)
        except SyntaxError:
            return False
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == class_name:
                for stmt in node.body:
                    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                        if stmt.target.id == attr_name:
                            return True
                    elif isinstance(stmt, ast.Assign):
                        for t in stmt.targets:
                            if isinstance(t, ast.Name) and t.id == attr_name:
                                return True
                    elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        if stmt.name == attr_name:
                            return True
                        if _method_assigns_self(stmt, attr_name):
                            return True
        return False

    def _module_has_attribute(self, file_rel: str, attr_name: str) -> bool:
        """Inspect top-level AST statements in file_rel for module constants or assignments."""
        code = self._read_snapshot_source(file_rel)
        if not code:
            return False
        try:
            tree = ast.parse(code, filename=file_rel)
        except SyntaxError:
            return False
        for stmt in tree.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                if stmt.target.id == attr_name:
                    return True
            elif isinstance(stmt, ast.Assign):
                for t in stmt.targets:
                    if isinstance(t, ast.Name) and t.id == attr_name:
                        return True
            elif isinstance(stmt, ast.ImportFrom):
                for alias in stmt.names:
                    if (alias.asname or alias.name) == attr_name:
                        return True
            elif isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    bound = alias.asname or alias.name.split(".", 1)[0]
                    if bound == attr_name:
                        return True
        return False

    def resolve_reference(self, ref: str) -> tuple[bool, set[str]]:
        """Resolve a path, directory prefix, or symbol reference against the indexed repository.

        Returns (found, set_of_indexed_code_files). Non-Python files existing on disk resolve as (True, set()).
        """
        raw = ref.strip().replace("\\", "/")
        while raw.startswith("./"):
            raw = raw[2:]
        if not raw:
            return False, set()

        no_trail = raw.rstrip("/")
        if no_trail in self.file_index:
            return True, {no_trail}

        prefix_matches = {
            f for f in self.file_index if f == no_trail or f.startswith(f"{no_trail}/")
        }
        if prefix_matches:
            return True, prefix_matches

        disk_target = (self.repo_root / no_trail).resolve()
        try:
            disk_target.relative_to(self.repo_root)
        except ValueError:
            disk_target = None  # type: ignore[assignment]
        if disk_target is not None and disk_target.exists():
            return True, set()

        if raw in self._qualified_aliases:
            qual = self._qualified_aliases[raw]
            return True, {self.qualified_symbol_to_file[qual]}

        if raw in self.symbol_to_files:
            return True, set(self.symbol_to_files[raw])

        if ":" in raw:
            mod_part, sym_part = raw.split(":", 1)
            mod_map = self._module_stems()
            if mod_part in mod_map:
                f_rel = mod_map[mod_part]
                info = self.file_index.get(f_rel)
                if info and sym_part in info.definitions:
                    return True, {f_rel}
                if "." in sym_part:
                    cls_name, mem = sym_part.split(".", 1)
                    if self._class_has_attribute(f_rel, cls_name, mem):
                        return True, {f_rel}
                if self._module_has_attribute(f_rel, sym_part):
                    return True, {f_rel}
            return False, set()

        if "." in raw:
            parts = raw.split(".")
            owner, tail = parts[0], ".".join(parts[1:])
            if owner in self.symbol_to_files:
                candidate = f"{owner}.{tail}"
                if candidate in self.symbol_to_files:
                    return True, set(self.symbol_to_files[candidate])
                matched_attr_files = {
                    f_rel
                    for f_rel in self.symbol_to_files[owner]
                    if self._class_has_attribute(f_rel, owner, tail)
                }
                if matched_attr_files:
                    return True, matched_attr_files
            mod_map = self._module_stems()
            mod_prefix = ".".join(parts[:-1])
            mem = parts[-1]
            if mod_prefix in mod_map:
                f_rel = mod_map[mod_prefix]
                info = self.file_index.get(f_rel)
                if info and mem in info.definitions:
                    return True, {f_rel}
                if self._module_has_attribute(f_rel, mem):
                    return True, {f_rel}
            if len(parts) >= 3:
                mod2 = ".".join(parts[:-2])
                cls_sym = f"{parts[-2]}.{parts[-1]}"
                if mod2 in mod_map:
                    f_rel = mod_map[mod2]
                    info = self.file_index.get(f_rel)
                    if info and cls_sym in info.definitions:
                        return True, {f_rel}
                    if self._class_has_attribute(f_rel, parts[-2], parts[-1]):
                        return True, {f_rel}

        return False, set()

    def index_docs(self) -> dict[str, set[str]]:
        """Scan active OKF/markdown docs in repo_root and build doc <-> code file edges."""
        # Optional OKF helpers. Graph remains usable without the okf module.
        try:
            from adk_dev_flow.okf import (
                RETIRED_DOC_STATUSES,
                extract_doc_code_anchors,
                is_doc_consistency_skipped,
                iter_markdown_files,
                split_frontmatter,
            )
        except ImportError:
            # Minimal fallback when okf is not available
            RETIRED_DOC_STATUSES = frozenset({"superseded", "archived", "deprecated", "disabled", "inactive"})

            def iter_markdown_files(root):  # type: ignore[misc]
                from pathlib import Path
                for p in Path(root).rglob("*.md"):
                    if any(part.startswith(".") and part != "." for part in p.parts):
                        continue
                    yield p

            def split_frontmatter(text: str):  # type: ignore[misc]
                import re
                m = re.match(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", text, re.DOTALL)
                if not m:
                    return {}, text, None
                try:
                    import yaml
                    meta = yaml.safe_load(m.group(1)) or {}
                    return meta if isinstance(meta, dict) else {}, text[m.end():], None
                except Exception as e:
                    return {}, text, str(e)

            def is_doc_consistency_skipped(rel: str) -> bool:  # type: ignore[misc]
                return False

            def extract_doc_code_anchors(meta, body, include_body_refs=True):  # type: ignore[misc]
                return {
                    "explicit_paths": list(meta.get("code_refs") or []),
                    "explicit_symbols": [],
                    "body_paths": [],
                    "body_symbols": [],
                }

        self.doc_to_code_files.clear()
        self.reverse_doc_deps.clear()
        for doc_path in iter_markdown_files(self.repo_root):
            rel_doc = doc_path.relative_to(self.repo_root).as_posix()
            if is_doc_consistency_skipped(rel_doc):
                continue
            try:
                raw_text = doc_path.read_text(encoding="utf-8")
            except Exception:
                continue
            meta, body, fm_err = split_frontmatter(raw_text)
            if fm_err or not isinstance(meta, dict):
                continue
            doc_type = str(meta.get("type") or "")
            if not doc_type or doc_type in ("ReviewVerdict", "AdoptedSpec"):
                continue
            status = str(meta.get("status") or "").strip().lower()
            if status in RETIRED_DOC_STATUSES:
                continue

            anchors = extract_doc_code_anchors(meta, body, include_body_refs=True)
            linked_files: set[str] = set()
            for ref in (
                anchors["explicit_paths"]
                + anchors["explicit_symbols"]
                + anchors["body_paths"]
                + anchors["body_symbols"]
            ):
                found, files = self.resolve_reference(ref)
                if found:
                    linked_files.update(files)
            if linked_files:
                self.doc_to_code_files[rel_doc] = linked_files
                for code_f in linked_files:
                    self.reverse_doc_deps.setdefault(code_f, set()).add(rel_doc)
        return self.doc_to_code_files

    def get_test_generation_context(
        self,
        target_paths_or_symbols: list[str],
        *,
        auto_narrow_from_git: bool = False,
    ) -> dict[str, Any]:
        """Generate structured context specifically tailored for Test Agents.

        Provides:
        1. 'impact': ImpactReport (impacted production, test files, callers).
        2. 'target_skeletons': Type-annotated skeletons for target files (no function bodies).
        3. 'impacted_caller_skeletons': Signatures of callers that invoke symbols in target files.
        4. 'impacted_tests_info': Existing test functions within the impacted test files.
        """
        report = self.analyze_impact(
            target_paths_or_symbols,
            auto_narrow_from_git=auto_narrow_from_git,
        )

        target_skeletons: dict[str, str] = {}
        for f in report.target_paths:
            norm = f.strip().replace("\\", "/")
            matching = [p for p in self.file_index if p == norm or p.endswith(f"/{norm}")]
            if not matching:
                if norm in self._qualified_aliases:
                    matching = [self.qualified_symbol_to_file[self._qualified_aliases[norm]]]
                elif norm in self.symbol_to_files:
                    matching = list(self.symbol_to_files[norm])
            for m in matching:
                code = self._read_snapshot_source(m)
                if code is not None:
                    target_skeletons[m] = generate_skeleton(code, file_path=m)

        caller_skeletons: dict[str, str] = {}
        for caller in report.impacted_callers:
            c_file = self.qualified_symbol_to_file.get(caller) or self.symbol_to_file.get(caller)
            bare_caller = caller.split(":", 1)[1] if ":" in caller else caller
            info = self.file_index.get(c_file) if c_file else None
            if info and bare_caller in info.definitions:
                sym = info.definitions[bare_caller]
                caller_skeletons[caller] = f"{c_file}:{sym.line_start} {sym.signature}"

        impacted_tests_info: dict[str, list[str]] = {}
        for tf in report.impacted_test_files:
            info = self.file_index.get(tf)
            if info:
                test_funcs = [
                    name
                    for name in info.definitions
                    if name.startswith("test_") or ".test_" in name
                ]
                impacted_tests_info[tf] = test_funcs

        return {
            "impact": report.to_dict(),
            "target_skeletons": target_skeletons,
            "impacted_caller_skeletons": caller_skeletons,
            "impacted_tests_info": impacted_tests_info,
        }

    def rank_files_personalized(
        self,
        seed_paths: Sequence[str],
        *,
        damping: float = 0.85,
        iterations: int = 20,
    ) -> dict[str, float]:
        """Rank repository files via Personalized PageRank seeded from *seed_paths*."""
        nodes = sorted(self.file_index.keys())
        if not nodes:
            return {}

        seed_set: set[str] = set()
        for raw_target in seed_paths:
            norm = raw_target.strip().replace("\\", "/").rstrip("/")
            if not norm:
                continue
            for cand in nodes:
                if cand == norm or cand.startswith(f"{norm}/") or cand.endswith(f"/{norm}"):
                    seed_set.add(cand)
            if not seed_set:
                if norm in self._qualified_aliases:
                    seed_set.add(self.qualified_symbol_to_file[self._qualified_aliases[norm]])
                elif norm in self.symbol_to_files:
                    seed_set.update(self.symbol_to_files[norm])
        seed_set &= set(nodes)
        if not seed_set:
            seed_set = set(nodes)

        seed_weight = 1.0 / len(seed_set)
        personalization = {n: (seed_weight if n in seed_set else 0.0) for n in nodes}

        adj: dict[str, dict[str, float]] = {n: {} for n in nodes}
        for u, info in self.file_index.items():
            for imp in info.internal_imports:
                if imp in adj and imp != u:
                    adj[u][imp] = adj[u].get(imp, 0.0) + 2.0
                    adj[imp][u] = adj[imp].get(u, 0.0) + 1.0

        for target_sym, callers in self.reverse_symbol_calls.items():
            callee_file = self.qualified_symbol_to_file.get(target_sym) or self.symbol_to_file.get(target_sym)
            if not callee_file or callee_file not in adj:
                continue
            for caller_sym in callers:
                caller_file = self.qualified_symbol_to_file.get(caller_sym) or self.symbol_to_file.get(caller_sym)
                if caller_file and caller_file in adj and caller_file != callee_file:
                    adj[caller_file][callee_file] = adj[caller_file].get(callee_file, 0.0) + 1.5
                    adj[callee_file][caller_file] = adj[callee_file].get(caller_file, 0.0) + 0.5

        ranks = dict(personalization)
        for _ in range(max(1, iterations)):
            nxt = {n: (1.0 - damping) * personalization[n] for n in nodes}
            dangling_mass = 0.0
            for u in nodes:
                out_edges = adj[u]
                total_w = sum(out_edges.values())
                if total_w <= 0.0:
                    dangling_mass += ranks[u]
                    continue
                share = damping * ranks[u] / total_w
                for v, w in out_edges.items():
                    nxt[v] += share * w
            if dangling_mass > 0.0:
                dangling_share = damping * dangling_mass
                for n in nodes:
                    nxt[n] += dangling_share * personalization[n]
            ranks = nxt

        return dict(sorted(ranks.items(), key=lambda kv: (-kv[1], kv[0])))

    def get_upstream_skeletons(
        self,
        target_paths_or_symbols: list[str],
        *,
        max_chars: int | None = None,
        max_files: int | None = None,
    ) -> dict[str, str]:
        """Extract read-only type skeletons for upstream modules, ordered by Personalized PageRank."""
        report = self.analyze_impact(target_paths_or_symbols)
        if not report.upstream_dependencies:
            return {}
        ranks = self.rank_files_personalized(target_paths_or_symbols)
        ordered_deps = sorted(
            report.upstream_dependencies,
            key=lambda dep: (-ranks.get(dep, 0.0), dep),
        )
        skeletons: dict[str, str] = {}
        used_chars = 0
        for dep in ordered_deps:
            if max_files is not None and len(skeletons) >= max_files:
                break
            code = self._read_snapshot_source(dep)
            if code is None:
                continue
            skel = generate_skeleton(code, file_path=dep)
            if max_chars is not None:
                if max_chars <= 0:
                    break
                if used_chars + len(skel) > max_chars:
                    if not skeletons:
                        skeletons[dep] = skel[:max_chars]
                        break
                    continue
            skeletons[dep] = skel
            used_chars += len(skel)
        return skeletons


def generate_skeleton(code: str, file_path: str = "") -> str:
    """Generate a clean type-stub skeleton by replacing function/method bodies with Ellipsis (...)."""
    try:
        tree = ast.parse(code, filename=file_path)
    except SyntaxError:
        return code

    class SkeletonTransformer(ast.NodeTransformer):
        def _transform_func(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> ast.AST:
            doc = ast.get_docstring(node)
            # Recursively preserve nested FunctionDef, AsyncFunctionDef, or ClassDef
            nested_defs: list[ast.stmt] = []
            for stmt in node.body:
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    nested_defs.append(self.visit(stmt))

            new_body: list[ast.stmt] = []
            if doc:
                new_body.append(ast.Expr(value=ast.Constant(value=doc)))
            new_body.extend(nested_defs)
            new_body.append(ast.Expr(value=ast.Constant(value=Ellipsis)))
            node.body = new_body
            return node

        def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
            return self._transform_func(node)

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
            return self._transform_func(node)

    new_tree = SkeletonTransformer().visit(tree)
    ast.fix_missing_locations(new_tree)
    try:
        return ast.unparse(new_tree)
    except Exception:
        return code


_SHELL_EXECUTABLES = frozenset(
    {
        "sh",
        "bash",
        "zsh",
        "dash",
        "ksh",
        "csh",
        "fish",
        "cmd",
        "cmd.exe",
        "powershell",
        "powershell.exe",
        "pwsh",
        "pwsh.exe",
    }
)


def _is_safe_subprocess_run(node: ast.Call) -> bool:
    """Return True for non-shell subprocess.run([...]) calls with a fixed non-shell program."""
    if (_get_call_name(node.func) or "") != "subprocess.run":
        return False

    cmd_arg: ast.AST | None = node.args[0] if node.args else None
    for kw in node.keywords:
        if kw.arg == "shell":
            if not (isinstance(kw.value, ast.Constant) and kw.value.value is False):
                return False
        elif kw.arg == "args" and cmd_arg is None:
            cmd_arg = kw.value

    if not isinstance(cmd_arg, (ast.List, ast.Tuple)) or not cmd_arg.elts:
        return False

    first = cmd_arg.elts[0]
    if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
        return False
    prog = first.value.strip().replace("\\", "/").rsplit("/", 1)[-1].lower()
    if not prog or prog in _SHELL_EXECUTABLES:
        return False
    return True


def audit_ast_diff(
    base_code: str,
    new_code: str,
    file_path: str = "",
    allowed_dangerous_calls: set[str] | Sequence | None = None,
) -> AstDiffReport:
    """Perform deterministic AST-level semantic audit between base code and modified code."""
    # 1. Syntax check on new code
    try:
        new_tree = ast.parse(new_code, filename=file_path)
    except SyntaxError as e:
        return AstDiffReport(
            file_path=file_path,
            syntax_ok=False,
            syntax_error=f"SyntaxError at line {e.lineno}: {e.msg}",
        )

    # Collect line suppression tags (# noqa: adk-ast / # noqa)
    suppressed_lines: set[int] = set()
    for idx, line in enumerate(new_code.splitlines(), 1):
        if re.search(r"#\s*noqa(?::\s*adk(?:-ast)?)?", line, re.IGNORECASE):
            suppressed_lines.add(idx)
            if line.strip().startswith("#"):
                suppressed_lines.add(idx + 1)

    allowed_calls = set(allowed_dangerous_calls or [])

    # 2. Syntax check on base code (if empty, treat as new file)
    base_tree: ast.AST | None = None
    if base_code.strip():
        try:
            base_tree = ast.parse(base_code, filename=file_path)
        except SyntaxError:
            base_tree = None

    report = AstDiffReport(file_path=file_path, syntax_ok=True)

    # 3. Dangerous node patterns inspection
    dangerous_calls = {
        "os.system",
        "os.popen",
        "subprocess.Popen",
        "subprocess.run",
        "subprocess.call",
        "eval",
        "exec",
        "__import__",
    }

    # Extend suppressed lines to start lines of multiline calls whose closing line has `# noqa`.
    for node in ast.walk(new_tree):
        if isinstance(node, ast.Call):
            s_ln = getattr(node, "lineno", -1)
            e_ln = getattr(node, "end_lineno", s_ln) or s_ln
            if e_ln in suppressed_lines and s_ln > 0:
                suppressed_lines.add(s_ln)

    def _is_node_suppressed(node: ast.AST) -> bool:
        lineno = getattr(node, "lineno", -1)
        end_lineno = getattr(node, "end_lineno", lineno) or lineno
        return lineno in suppressed_lines or end_lineno in suppressed_lines

    safe_subprocess_lines: set[int] = set()

    for node in ast.walk(new_tree):
        if _is_node_suppressed(node):
            continue

        if isinstance(node, ast.Call):
            call_name = _get_call_name(node.func) or ""
            if call_name in allowed_calls:
                continue
            if _is_safe_subprocess_run(node):
                safe_subprocess_lines.add(getattr(node, "lineno", -1))
                continue
            if call_name in dangerous_calls or any(
                f"[{d!r}]" in call_name for d in ("eval", "exec", "system", "popen")
            ):
                report.dangerous_nodes.append(f"发现危险函数调用 `{call_name}` (line {node.lineno})")
            elif call_name == "getattr" and len(node.args) >= 2:
                target_mod = _get_call_name(node.args[0]) or ""
                attr_arg = node.args[1]
                if isinstance(attr_arg, ast.Constant) and isinstance(attr_arg.value, str):
                    if attr_arg.value in ("system", "popen", "eval", "exec", "spawn", "__builtins__"):  # noqa: adk-ast
                        report.dangerous_nodes.append(
                            f"发现反射危险函数调用 `getattr({target_mod}, '{attr_arg.value}')` (line {node.lineno})"
                        )
                elif isinstance(attr_arg, (ast.BinOp, ast.JoinedStr, ast.Call)):
                    if target_mod in ("os", "subprocess", "builtins", "__builtins__", "sys"):  # noqa: adk-ast
                        report.dangerous_nodes.append(
                            f"发现敏感模块上的动态反射调用 `getattr({target_mod}, <dynamic>)` (line {node.lineno})"
                        )
            elif call_name in ("globals", "locals", "vars", "__import__"):
                report.dangerous_nodes.append(
                    f"发现全局作用域反射或内建提权访问 `{call_name}()` (line {node.lineno})"
                )
        elif isinstance(node, ast.Name) and node.id == "__builtins__":  # noqa: adk-ast
            report.dangerous_nodes.append(f"发现内建提权命名空间访问 `__builtins__` (line {node.lineno})")
        elif isinstance(node, ast.Constant) and node.value == "__builtins__":  # noqa: adk-ast
            report.dangerous_nodes.append(f"发现敏感内建属性索引 `'__builtins__'` (line {node.lineno})")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in ("pty", "shelve"):
                    report.dangerous_nodes.append(f"发现敏感模块导入 `{alias.name}` (line {node.lineno})")
        elif isinstance(node, ast.Assign):
            # Check for suspicious hardcoded secret token patterns or decoded credentials
            for target in node.targets:
                if isinstance(target, ast.Name):
                    target_lower = target.id.lower()
                    if any(k in target_lower for k in ("secret", "token", "password", "api_key")):
                        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                            val = node.value.value
                            if len(val) >= 16 and not val.startswith("env:") and not val.startswith("$"):
                                report.dangerous_nodes.append(
                                    f"疑似硬编码凭据 `{target.id} = '***'` (line {node.lineno})"
                                )
                        elif isinstance(node.value, ast.Call):
                            val_fn = _get_call_name(node.value.func) or ""
                            if any(
                                kw in val_fn.lower()
                                for kw in ("b64decode", "decode", "fromhex", "decrypt")
                            ):
                                report.dangerous_nodes.append(
                                    f"疑似混淆还原敏感凭据 `{target.id} = {val_fn}(...)` (line {node.lineno})"
                                )

    # 3b. CPG DFG-based taint flow analysis.
    # Taint is scoped per top-level function or class method: sources,
    # adjacency table and sink checks are confined to a single callable's
    # subgraph, so same-name parameters of different functions/methods cannot
    # cross-talk through a file-level graph. Module-level code has no formal
    # parameters and yields no taint.
    def _collect_callable_scopes(
        stmts: list[ast.stmt], *, in_class: bool = False
    ) -> list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, bool]]:
        scopes: list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, bool]] = []
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                scopes.append((stmt, in_class))
            elif isinstance(stmt, ast.ClassDef):
                scopes.extend(_collect_callable_scopes(stmt.body, in_class=True))
        return scopes

    try:
        for fn_node, is_method in _collect_callable_scopes(new_tree.body):
            fn_module = ast.Module(body=[fn_node], type_ignores=[])
            builder = CpgBuilder(new_code, file_path=file_path)
            _, _, dfg_edges = builder.build(fn_module)

            adj: dict[tuple[str, int], list[DfgEdge]] = {}
            for edge in dfg_edges:
                adj.setdefault((edge.source_var, edge.source_line), []).append(edge)

            # Collect formal parameter (name, def_line) pairs for fn_node and any nested defs.
            param_sources: list[tuple[str, int]] = []
            for item in ast.walk(fn_node):
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for arg_name in iter_arg_names(item.args):
                        if is_method and item is fn_node and arg_name in ("self", "cls"):
                            continue
                        key = (arg_name, item.lineno)
                        if key not in param_sources:
                            param_sources.append(key)

            # Trace reachable targets from parameters scoped by exact (var, def_line)
            for p_name, p_line in param_sources:
                start = (p_name, p_line)
                visited = {start}
                queue = [start]
                while queue:
                    curr = queue.pop(0)
                    for edge in adj.get(curr, []):
                        nxt_key = (edge.target_var, edge.target_line)
                        abs_line = edge.target_line
                        if abs_line in suppressed_lines:
                            continue
                        if edge.target_var.startswith("call:subprocess.run@") and abs_line in safe_subprocess_lines:
                            continue
                        callee_name = (
                            edge.target_var[5:].split("@", 1)[0]
                            if edge.target_var.startswith("call:")
                            else ""
                        )
                        if callee_name in (
                            "eval",
                            "exec",
                            "__import__",
                            "builtins.eval",
                            "builtins.exec",
                            "builtins.__import__",
                            "os.system",
                            "os.popen",
                        ) or callee_name.startswith(("subprocess.",)):
                            report.dangerous_nodes.append(
                                f"检测到污点变量 `{p_name}` 流入危险函数 `{edge.target_var}` (line {abs_line})"
                            )
                        if nxt_key not in visited:
                            visited.add(nxt_key)
                            queue.append(nxt_key)
    except Exception as exc:
        raise RuntimeError(f"AST audit internal error in {file_path}: {exc}") from exc

    # 4. Breaking change detection against base code
    if base_tree:
        base_visitor = SymbolVisitor(base_code.splitlines())
        base_visitor.visit(base_tree)

        new_visitor = SymbolVisitor(new_code.splitlines())
        new_visitor.visit(new_tree)

        # Check for deleted public symbols
        for sym_name, sym in base_visitor.definitions.items():
            # Only care about public API (not starting with _, not local closure)
            if getattr(sym, "is_local", False) or "<locals>" in sym_name:
                continue
            short_name = sym_name.split(".")[-1]
            if short_name.startswith("_"):
                continue

            if sym_name not in new_visitor.definitions:
                report.breaking_issues.append(f"删除了公共符号 `{sym_name}`")
            else:
                new_sym = new_visitor.definitions[sym_name]
                if getattr(new_sym, "is_local", False) or "<locals>" in sym_name:
                    continue
                if new_sym.line_start in suppressed_lines:
                    continue

                # Check for removed parameters
                base_params = [p for p in sym.parameters if not p.startswith("*")]
                new_params = [p for p in new_sym.parameters if not p.startswith("*")]

                # Check if old required parameter was removed
                for p in base_params:
                    if p not in new_params and p != "self" and p != "cls":
                        report.breaking_issues.append(
                            f"符号 `{sym_name}` 移除了参数 `{p}` (破坏向后兼容性)"
                        )

                # Check if old optional parameter had its default removed (making it required)
                for p in base_params:
                    if p in new_params and p in sym.param_defaults and p not in new_sym.param_defaults:
                        report.breaking_issues.append(
                            f"符号 `{sym_name}` 将原有可选参数 `{p}` 改为无默认值的必填参数 (破坏向后兼容性)"
                        )

                # Check if new required parameter was added without a default
                for p in new_params:
                    if p not in base_params and p != "self" and p != "cls":
                        if p not in new_sym.param_defaults:
                            report.breaking_issues.append(
                                f"符号 `{sym_name}` 新增了无默认值的必填参数 `{p}` (可能导致调用方崩溃)"
                            )

    return report


def cli_main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="adk-dev-flow-impact",
        description="AST-powered code graph and impact radius analyzer for Python repositories.",
    )
    parser.add_argument("targets", nargs="+", help="Target file paths or symbol names to analyze.")
    parser.add_argument(
        "--repo-root",
        default=".",
        help="Repository root directory (default: current directory).",
    )
    parser.add_argument(
        "--working-tree",
        action="store_true",
        help="Overlay uncommitted working-tree changes onto the CAS git baseline.",
    )
    args = parser.parse_args(argv)

    with CodeGraph(args.repo_root) as cg:
        if args.working_tree:
            cg.sync_working_tree()
        else:
            cg.index_repo()
        report = cg.analyze_impact(args.targets)

    print("=" * 60)
    print("🔍 ADK AST 代码图谱与影响面分析报告")
    print("=" * 60)
    print(f"📌 目标路径/符号: {', '.join(report.target_paths)}")
    print(f"\n📦 关联生产文件 ({len(report.impacted_production_files)}):")
    for f in report.impacted_production_files:
        print(f"  - {f}")
    print(f"\n🧪 受影响测试套件 ({len(report.impacted_test_files)}):")
    for f in report.impacted_test_files:
        print(f"  - {f}")
    print(f"\n🔗 受波及调用点 ({len(report.impacted_callers)}):")
    for c in report.impacted_callers[:15]:
        print(f"  - {c}")
    if len(report.impacted_callers) > 15:
        print(f"  ... 另有 {len(report.impacted_callers) - 15} 个调用点")
    print(f"\n🛡️ 建议 allowed_paths ({len(report.suggested_allowed_paths)}):")
    for f in report.suggested_allowed_paths:
        print(f"  - {f}")
    print("\n" + "=" * 60)
    print(f"💡 {report.summary}")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(cli_main())

