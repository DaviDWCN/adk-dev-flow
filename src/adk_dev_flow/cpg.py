from __future__ import annotations

import ast
import hashlib
import json
import sqlite3
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class CfgNode:
    id: int
    label: str
    line: int
    node_type: str  # 'entry', 'exit', 'statement', 'branch_cond', 'loop_cond', 'call', 'return'

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> CfgNode:
        return cls(**d)


@dataclass
class CfgEdge:
    source: int
    target: int
    kind: str  # 'next', 'branch_true', 'branch_false', 'loop_body', 'loop_exit', 'jump'

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> CfgEdge:
        return cls(**d)


@dataclass
class DfgEdge:
    source_var: str
    target_var: str
    source_line: int
    target_line: int
    kind: str  # 'def_use', 'param_pass', 'taint_prop'

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> DfgEdge:
        return cls(**d)


@dataclass
class CpgEdge:
    source_symbol: str
    target_symbol: str
    edge_kind: str  # 'CALL', 'IMPORT', 'DATA_FLOW', 'REACHING_DEF'
    source_blob: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> CpgEdge:
        return cls(**d)


class FileCpg:
    """Per-file AST, CFG, and DFG container with optional lazy CFG/DFG hydration."""

    def __init__(
        self,
        file_path: str,
        blob_oid: str,
        content_hash: str,
        ast_info: Any,
        cfg_nodes: list[CfgNode] | None = None,
        cfg_edges: list[CfgEdge] | None = None,
        dfg_edges: list[DfgEdge] | None = None,
        *,
        _flow_loader: Any = None,
    ) -> None:
        self.file_path = file_path
        self.blob_oid = blob_oid
        self.content_hash = content_hash
        self.ast_info = ast_info
        self._flow_loader = _flow_loader
        if _flow_loader is not None and cfg_nodes is None and cfg_edges is None and dfg_edges is None:
            self._flow_loaded = False
            self._cfg_nodes: list[CfgNode] = []
            self._cfg_edges: list[CfgEdge] = []
            self._dfg_edges: list[DfgEdge] = []
        else:
            self._flow_loaded = True
            self._cfg_nodes = list(cfg_nodes) if cfg_nodes is not None else []
            self._cfg_edges = list(cfg_edges) if cfg_edges is not None else []
            self._dfg_edges = list(dfg_edges) if dfg_edges is not None else []

    def _ensure_flow_loaded(self) -> None:
        if not self._flow_loaded and self._flow_loader is not None:
            loader = self._flow_loader
            self._flow_loader = None
            self._flow_loaded = True
            loaded = loader()
            if loaded is not None:
                nodes, edges, dfg = loaded
                self._cfg_nodes = nodes
                self._cfg_edges = edges
                self._dfg_edges = dfg

    @property
    def cfg_nodes(self) -> list[CfgNode]:
        self._ensure_flow_loaded()
        return self._cfg_nodes

    @cfg_nodes.setter
    def cfg_nodes(self, value: list[CfgNode]) -> None:
        self._flow_loaded = True
        self._flow_loader = None
        self._cfg_nodes = value

    @property
    def cfg_edges(self) -> list[CfgEdge]:
        self._ensure_flow_loaded()
        return self._cfg_edges

    @cfg_edges.setter
    def cfg_edges(self, value: list[CfgEdge]) -> None:
        self._flow_loaded = True
        self._flow_loader = None
        self._cfg_edges = value

    @property
    def dfg_edges(self) -> list[DfgEdge]:
        self._ensure_flow_loaded()
        return self._dfg_edges

    @dfg_edges.setter
    def dfg_edges(self, value: list[DfgEdge]) -> None:
        self._flow_loaded = True
        self._flow_loader = None
        self._dfg_edges = value

    def to_ast_dict(self) -> dict[str, Any]:
        ast_dict = self.ast_info.to_dict() if hasattr(self.ast_info, "to_dict") else self.ast_info
        return {
            "file_path": self.file_path,
            "blob_oid": self.blob_oid,
            "content_hash": self.content_hash,
            "ast_info": ast_dict,
        }

    def to_flow_dict(self) -> dict[str, Any]:
        return {
            "cfg_nodes": [n.to_dict() for n in self.cfg_nodes],
            "cfg_edges": [e.to_dict() for e in self.cfg_edges],
            "dfg_edges": [d.to_dict() for d in self.dfg_edges],
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.to_ast_dict(),
            **self.to_flow_dict(),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any], ast_info_cls: Any = None) -> FileCpg:
        ast_raw = d.get("ast_info", {})
        if ast_info_cls and hasattr(ast_info_cls, "from_dict") and isinstance(ast_raw, dict):
            ast_info = ast_info_cls.from_dict(ast_raw)
        else:
            ast_info = ast_raw

        return cls(
            file_path=d["file_path"],
            blob_oid=d["blob_oid"],
            content_hash=d["content_hash"],
            ast_info=ast_info,
            cfg_nodes=[CfgNode.from_dict(n) for n in d.get("cfg_nodes", [])],
            cfg_edges=[CfgEdge.from_dict(e) for e in d.get("cfg_edges", [])],
            dfg_edges=[DfgEdge.from_dict(e) for e in d.get("dfg_edges", [])],
        )


def compute_git_blob_oid(data: bytes | str) -> str:
    """Compute exact Git object ID for a blob (100% matches git hash-object)."""
    raw_bytes = data.encode("utf-8") if isinstance(data, str) else data
    header = f"blob {len(raw_bytes)}\0".encode("ascii")
    return hashlib.sha1(header + raw_bytes).hexdigest()


def compute_content_hash(data: bytes | str) -> str:
    """Compute SHA-256 content hash."""
    raw_bytes = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw_bytes).hexdigest()


_LITERAL_RECEIVER_TYPES: dict[type, str] = {
    str: "str",
    bytes: "bytes",
}


def _get_call_name(node: ast.AST, *, preserve_dynamic_receiver: bool = False) -> str | None:
    """Extract symbol name from an ast.Call target expression."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _get_call_name(node.value, preserve_dynamic_receiver=preserve_dynamic_receiver)
        if parent:
            return f"{parent}.{node.attr}"
        if preserve_dynamic_receiver:
            if isinstance(node.value, ast.Constant):
                lit_cls = _LITERAL_RECEIVER_TYPES.get(type(node.value.value))
                if lit_cls:
                    return f"{lit_cls}.{node.attr}"
            elif isinstance(node.value, (ast.List, ast.ListComp)):
                return f"list.{node.attr}"
            elif isinstance(node.value, (ast.Dict, ast.DictComp)):
                return f"dict.{node.attr}"
            elif isinstance(node.value, (ast.Set, ast.SetComp)):
                return f"set.{node.attr}"
            elif isinstance(node.value, ast.Tuple):
                return f"tuple.{node.attr}"
            return f"<expr>.{node.attr}"
        return node.attr
    if isinstance(node, ast.Subscript):
        parent = _get_call_name(node.value, preserve_dynamic_receiver=preserve_dynamic_receiver)
        if parent and isinstance(node.slice, ast.Constant):
            return f"{parent}[{node.slice.value!r}]"
        return parent
    return None


def iter_arg_names(args: ast.arguments) -> list[str]:
    """Return all formal parameter names from an ast.arguments node in declaration order."""
    names: list[str] = []
    for arg in (*getattr(args, "posonlyargs", ()), *args.args, *args.kwonlyargs):
        if arg.arg not in names:
            names.append(arg.arg)
    for star_arg in (args.vararg, args.kwarg):
        if star_arg is not None and star_arg.arg not in names:
            names.append(star_arg.arg)
    return names


class CpgBuilder:
    """Constructs intra-procedural CFG and DFG from a Python AST."""

    def __init__(self, code: str, file_path: str = "") -> None:
        self.code = code
        self.file_path = file_path
        self.cfg_nodes: list[CfgNode] = []
        self.cfg_edges: list[CfgEdge] = []
        self.dfg_edges: list[DfgEdge] = []
        self._next_node_id = 1

    def _alloc_node(self, label: str, line: int, node_type: str) -> CfgNode:
        node = CfgNode(id=self._next_node_id, label=label, line=line, node_type=node_type)
        self._next_node_id += 1
        self.cfg_nodes.append(node)
        return node

    def build(self, tree: ast.AST) -> tuple[list[CfgNode], list[CfgEdge], list[DfgEdge]]:
        self.cfg_nodes.clear()
        self.cfg_edges.clear()
        self.dfg_edges.clear()
        self._next_node_id = 1

        for item in getattr(tree, "body", []):
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self._build_function(item)
            elif isinstance(item, ast.ClassDef):
                for m in item.body:
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        self._build_function(m)
            else:
                self._visit_stmt(item, None)

        return self.cfg_nodes, self.cfg_edges, self.dfg_edges

    def _build_function(
        self,
        fn: ast.FunctionDef | ast.AsyncFunctionDef,
        outer_defs: dict[str, set[int]] | None = None,
    ) -> None:
        entry = self._alloc_node(f"entry:{fn.name}", fn.lineno, "entry")
        exit_node = self._alloc_node(f"exit:{fn.name}", getattr(fn, "end_lineno", fn.lineno) or fn.lineno, "exit")

        inner_params = set(iter_arg_names(fn.args))
        local_assigned, nonlocals = self._collect_local_bindings(fn.body)
        shadowed = (inner_params | local_assigned) - nonlocals

        # Inherit non-shadowed closure bindings; record own parameters at fn.lineno.
        var_defs: dict[str, set[int]] = {}
        if outer_defs:
            for k, lines in outer_defs.items():
                if k not in shadowed and lines:
                    var_defs[k] = set(lines)
        for arg_name in iter_arg_names(fn.args):
            var_defs[arg_name] = {fn.lineno}

        prev = self._visit_stmt_seq(fn.body, entry, var_defs, exit_node)

        if prev is not None and prev != exit_node:
            self.cfg_edges.append(CfgEdge(source=prev.id, target=exit_node.id, kind="next"))

    @staticmethod
    def _collect_local_bindings(stmts: list[ast.stmt]) -> tuple[set[str], set[str]]:
        """Collect variable names locally bound in stmts without entering nested scopes."""
        assigned: set[str] = set()
        nonlocals: set[str] = set()
        stack: list[ast.AST] = list(stmts)
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                assigned.add(node.name)
                continue
            if isinstance(node, ast.ClassDef):
                assigned.add(node.name)
                continue
            if isinstance(node, (ast.Nonlocal, ast.Global)):
                nonlocals.update(node.names)
                continue
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                assigned.add(node.id)
                continue
            if isinstance(node, ast.ExceptHandler) and node.name:
                assigned.add(node.name)
            stack.extend(ast.iter_child_nodes(node))
        return assigned, nonlocals

    @staticmethod
    def _iter_shallow_nodes(root: ast.AST):
        """Yield AST nodes under root without crossing into nested def/class bodies."""
        stack: list[ast.AST] = [root]
        while stack:
            curr = stack.pop()
            yield curr
            for child in ast.iter_child_nodes(curr):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue
                stack.append(child)

    def _extract_names(self, node: ast.AST) -> set[str]:
        names: set[str] = set()
        for sub in self._iter_shallow_nodes(node):
            if isinstance(sub, ast.Name):
                names.add(sub.id)
        return names

    def _trace_call_args(self, node: ast.AST, var_defs: dict[str, set[int]], line: int) -> None:
        """Trace call arguments into DFG as param_pass edges (taint propagation)."""
        for sub in self._iter_shallow_nodes(node):
            if isinstance(sub, ast.Call):
                call_line = getattr(sub, "lineno", line)
                call_name = _get_call_name(sub.func) or ""
                call_label = f"call:{call_name}@{call_line}" if call_name else f"call@{call_line}"
                call_arg_nodes = [*sub.args, *(kw.value for kw in sub.keywords)]
                for arg in call_arg_nodes:
                    for u in self._extract_names(arg):
                        if u in var_defs:
                            for src_line in sorted(var_defs[u]):
                                self.dfg_edges.append(
                                    DfgEdge(
                                        source_var=u,
                                        target_var=call_label,
                                        source_line=src_line,
                                        target_line=call_line,
                                        kind="param_pass",
                                    )
                                )

    def _record_def_use(
        self,
        targets: list[str],
        used_vars: set[str],
        var_defs: dict[str, set[int]],
        line: int,
    ) -> None:
        """Emit def_use edges from used_vars to targets and update reaching-def lines."""
        for t in targets:
            for u in used_vars:
                for src_line in sorted(var_defs.get(u, {line})):
                    self.dfg_edges.append(
                        DfgEdge(
                            source_var=u,
                            target_var=t,
                            source_line=src_line,
                            target_line=line,
                            kind="def_use",
                        )
                    )
        for t in targets:
            var_defs[t] = {line}

    def _visit_stmt_seq(
        self,
        stmts: list[ast.stmt],
        prev: CfgNode | None,
        var_defs: dict[str, set[int]],
        exit_node: CfgNode | None,
    ) -> CfgNode | None:
        curr = prev
        for s in stmts:
            curr = self._visit_stmt(s, curr, var_defs, exit_node)
        return curr

    def _visit_branch(
        self,
        anchor: CfgNode,
        edge_kind: str,
        stmts: list[ast.stmt],
        branch_defs: dict[str, set[int]],
        exit_node: CfgNode | None,
    ) -> CfgNode | None:
        curr: CfgNode | None = anchor
        first = True
        for s in stmts:
            if first:
                s_node = self._visit_stmt(s, None, branch_defs, exit_node)
                if s_node:
                    self.cfg_edges.append(CfgEdge(source=anchor.id, target=s_node.id, kind=edge_kind))
                    curr = s_node
                    first = False
            else:
                curr = self._visit_stmt(s, curr, branch_defs, exit_node)
        return curr

    @staticmethod
    def _clone_defs(var_defs: dict[str, set[int]]) -> dict[str, set[int]]:
        return {k: set(v) for k, v in var_defs.items()}

    @staticmethod
    def _merge_branch_defs(
        var_defs: dict[str, set[int]],
        *branches: dict[str, set[int]],
    ) -> None:
        if not branches:
            return
        all_keys: set[str] = set()
        for b in branches:
            all_keys.update(b.keys())
        merged: dict[str, set[int]] = {}
        for k in all_keys:
            lines: set[int] = set()
            for b in branches:
                lines.update(b.get(k, ()))
            if lines:
                merged[k] = lines
        var_defs.clear()
        var_defs.update(merged)

    def _visit_stmt(
        self,
        stmt: ast.AST,
        prev: CfgNode | None,
        var_defs: dict[str, set[int]] | None = None,
        exit_node: CfgNode | None = None,
    ) -> CfgNode | None:
        if var_defs is None:
            var_defs = {}

        line = getattr(stmt, "lineno", 1)

        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            stmt_node = self._alloc_node(f"def:{stmt.name}", line, "statement")
            if prev:
                self.cfg_edges.append(CfgEdge(source=prev.id, target=stmt_node.id, kind="next"))
            for dec in stmt.decorator_list:
                self._trace_call_args(dec, var_defs, line)
            for d_expr in (*stmt.args.defaults, *stmt.args.kw_defaults):
                if d_expr is not None:
                    self._trace_call_args(d_expr, var_defs, line)
            self._build_function(stmt, outer_defs=var_defs)
            var_defs[stmt.name] = {line}
            return stmt_node

        if isinstance(stmt, ast.ClassDef):
            stmt_node = self._alloc_node(f"class:{stmt.name}", line, "statement")
            if prev:
                self.cfg_edges.append(CfgEdge(source=prev.id, target=stmt_node.id, kind="next"))
            for expr in (*stmt.decorator_list, *stmt.bases, *(kw.value for kw in stmt.keywords)):
                self._trace_call_args(expr, var_defs, line)
            for item in stmt.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self._build_function(item, outer_defs=var_defs)
                else:
                    self._trace_call_args(item, var_defs, getattr(item, "lineno", line))
            var_defs[stmt.name] = {line}
            return stmt_node

        if isinstance(stmt, ast.If):
            cond_node = self._alloc_node("if_cond", line, "branch_cond")
            if prev:
                self.cfg_edges.append(CfgEdge(source=prev.id, target=cond_node.id, kind="next"))

            for v in self._extract_names(stmt.test):
                if v in var_defs:
                    for src_line in sorted(var_defs[v]):
                        self.dfg_edges.append(
                            DfgEdge(source_var=v, target_var=f"cond@{line}", source_line=src_line, target_line=line, kind="def_use")
                        )

            self._trace_call_args(stmt.test, var_defs, line)

            true_defs = self._clone_defs(var_defs)
            curr_true = self._visit_branch(cond_node, "branch_true", stmt.body, true_defs, exit_node)

            false_defs = self._clone_defs(var_defs)
            curr_false = self._visit_branch(cond_node, "branch_false", stmt.orelse, false_defs, exit_node)

            join_node = self._alloc_node("if_join", getattr(stmt, "end_lineno", line) or line, "statement")
            if not stmt.orelse:
                self.cfg_edges.append(CfgEdge(source=cond_node.id, target=join_node.id, kind="branch_false"))
            if curr_true and curr_true.node_type != "return":
                self.cfg_edges.append(CfgEdge(source=curr_true.id, target=join_node.id, kind="next"))
            if stmt.orelse and curr_false and curr_false.node_type != "return":
                self.cfg_edges.append(CfgEdge(source=curr_false.id, target=join_node.id, kind="next"))
            self._merge_branch_defs(var_defs, true_defs, false_defs)
            return join_node

        elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
            loop_node = self._alloc_node("loop_head", line, "loop_cond")
            if prev:
                self.cfg_edges.append(CfgEdge(source=prev.id, target=loop_node.id, kind="next"))

            if isinstance(stmt, (ast.For, ast.AsyncFor)):
                self._trace_call_args(stmt.iter, var_defs, line)
                iter_vars = self._extract_names(stmt.iter)
                loop_targets = list(self._extract_names(stmt.target))
                if loop_targets and iter_vars:
                    self._record_def_use(loop_targets, iter_vars, var_defs, line)
                elif loop_targets:
                    for t in loop_targets:
                        var_defs[t] = {line}
            else:
                self._trace_call_args(stmt.test, var_defs, line)

            curr = self._visit_branch(loop_node, "loop_body", stmt.body, var_defs, exit_node)
            if stmt.orelse:
                curr = self._visit_stmt_seq(stmt.orelse, curr, var_defs, exit_node)

            loop_exit = self._alloc_node("loop_exit", getattr(stmt, "end_lineno", line) or line, "statement")
            self.cfg_edges.append(CfgEdge(source=loop_node.id, target=loop_exit.id, kind="loop_exit"))
            if curr and curr.node_type != "return":
                self.cfg_edges.append(CfgEdge(source=curr.id, target=loop_node.id, kind="next"))
            return loop_exit

        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            with_node = self._alloc_node("with", line, "statement")
            if prev:
                self.cfg_edges.append(CfgEdge(source=prev.id, target=with_node.id, kind="next"))
            for item in stmt.items:
                self._trace_call_args(item.context_expr, var_defs, line)
                if item.optional_vars is not None:
                    used_ctx = self._extract_names(item.context_expr)
                    opt_targets = list(self._extract_names(item.optional_vars))
                    if opt_targets:
                        self._record_def_use(opt_targets, used_ctx, var_defs, line)
            curr = self._visit_stmt_seq(stmt.body, with_node, var_defs, exit_node)
            return curr

        elif isinstance(stmt, ast.Try) or (hasattr(ast, "TryStar") and isinstance(stmt, ast.TryStar)):
            try_node = self._alloc_node("try", line, "statement")
            if prev:
                self.cfg_edges.append(CfgEdge(source=prev.id, target=try_node.id, kind="next"))

            pre_try_defs = self._clone_defs(var_defs)
            try_defs = self._clone_defs(pre_try_defs)
            curr = self._visit_stmt_seq(stmt.body, try_node, try_defs, exit_node)

            branch_defs_list: list[dict[str, set[int]]] = [try_defs]
            join_node = self._alloc_node("try_join", getattr(stmt, "end_lineno", line) or line, "statement")
            if curr and curr.node_type != "return":
                self.cfg_edges.append(CfgEdge(source=curr.id, target=join_node.id, kind="next"))

            if stmt.orelse:
                curr_else = self._visit_stmt_seq(stmt.orelse, curr, try_defs, exit_node)
                if curr_else and curr_else.node_type != "return":
                    self.cfg_edges.append(CfgEdge(source=curr_else.id, target=join_node.id, kind="next"))

            for handler in stmt.handlers:
                # Exception may be raised after partial assignments in try.body.
                h_defs = self._clone_defs(pre_try_defs)
                for k, lines in try_defs.items():
                    h_defs.setdefault(k, set()).update(lines)
                h_line = getattr(handler, "lineno", line)
                if handler.name:
                    h_defs[handler.name] = {h_line}
                curr_h = self._visit_branch(try_node, "next", handler.body, h_defs, exit_node)
                if curr_h and curr_h.node_type != "return":
                    self.cfg_edges.append(CfgEdge(source=curr_h.id, target=join_node.id, kind="next"))
                branch_defs_list.append(h_defs)

            self._merge_branch_defs(var_defs, *branch_defs_list)
            if stmt.finalbody:
                return self._visit_stmt_seq(stmt.finalbody, join_node, var_defs, exit_node)
            return join_node

        elif hasattr(ast, "Match") and isinstance(stmt, ast.Match):
            match_node = self._alloc_node("match_cond", line, "branch_cond")
            if prev:
                self.cfg_edges.append(CfgEdge(source=prev.id, target=match_node.id, kind="next"))
            self._trace_call_args(stmt.subject, var_defs, line)
            join_node = self._alloc_node("match_join", getattr(stmt, "end_lineno", line) or line, "statement")
            case_defs_list: list[dict[str, set[int]]] = []
            for case in stmt.cases:
                c_defs = self._clone_defs(var_defs)
                if case.guard is not None:
                    self._trace_call_args(case.guard, c_defs, getattr(case.guard, "lineno", line))
                curr_c = self._visit_branch(match_node, "branch_true", case.body, c_defs, exit_node)
                if curr_c and curr_c.node_type != "return":
                    self.cfg_edges.append(CfgEdge(source=curr_c.id, target=join_node.id, kind="next"))
                case_defs_list.append(c_defs)
            self._merge_branch_defs(var_defs, *case_defs_list)
            return join_node

        elif isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            stmt_node = self._alloc_node("assign", line, "statement")
            if prev:
                self.cfg_edges.append(CfgEdge(source=prev.id, target=stmt_node.id, kind="next"))

            targets: list[str] = []
            if isinstance(stmt, ast.Assign):
                for t in stmt.targets:
                    targets.extend(list(self._extract_names(t)))
                val_node = stmt.value
                aug_reads: set[str] = set()
            elif isinstance(stmt, ast.AnnAssign):
                targets.extend(list(self._extract_names(stmt.target)))
                val_node = stmt.value
                aug_reads = set()
            else:  # AugAssign
                targets.extend(list(self._extract_names(stmt.target)))
                val_node = stmt.value
                aug_reads = set(targets)

            self._trace_call_args(stmt, var_defs, line)

            used_vars = (self._extract_names(val_node) if val_node else set()) | aug_reads
            self._record_def_use(targets, used_vars, var_defs, line)

            return stmt_node

        elif isinstance(stmt, ast.Return):
            ret_node = self._alloc_node("return", line, "return")
            if prev:
                self.cfg_edges.append(CfgEdge(source=prev.id, target=ret_node.id, kind="next"))
            if exit_node:
                self.cfg_edges.append(CfgEdge(source=ret_node.id, target=exit_node.id, kind="jump"))

            self._trace_call_args(stmt, var_defs, line)

            if stmt.value:
                used_vars = self._extract_names(stmt.value)
                for u in used_vars:
                    for src_line in sorted(var_defs.get(u, {line})):
                        self.dfg_edges.append(
                            DfgEdge(source_var=u, target_var="<return>", source_line=src_line, target_line=line, kind="def_use")
                        )
            return ret_node

        else:
            stmt_node = self._alloc_node("stmt", line, "statement")
            if prev:
                self.cfg_edges.append(CfgEdge(source=prev.id, target=stmt_node.id, kind="next"))
            self._trace_call_args(stmt, var_defs, line)
            return stmt_node


class CpgStore:
    """SQLite-based Content-Addressable Storage (CAS) for AST, CFG, DFG, and resource metadata."""

    # Bump this when the cached serialization format changes. A store opened
    # with a different recorded version is fully rebuilt (no row-level migration).
    SCHEMA_VERSION = 6

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: sqlite3.Connection | None = None
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(
                str(self.db_path),
                timeout=10.0,
                check_same_thread=False,
            )
            # High-performance, concurrent WAL mode
            self._conn.execute("PRAGMA journal_mode = WAL;")
            self._conn.execute("PRAGMA synchronous = NORMAL;")
            self._conn.execute("PRAGMA busy_timeout = 5000;")
        return self._conn

    def _init_db(self) -> None:
        conn = self._get_conn()
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS cpg_store_meta (
                    key   TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            row = conn.execute(
                "SELECT value FROM cpg_store_meta WHERE key = 'schema_version'"
            ).fetchone()
            if row is None or row[0] != str(self.SCHEMA_VERSION):
                # Version missing (legacy store) or mismatched: drop everything
                # and rebuild from scratch — no row-level migration.
                conn.executescript(
                    """
                    DROP TABLE IF EXISTS cpg_blob_cache;
                    DROP TABLE IF EXISTS cpg_resource_cache;
                    DROP TABLE IF EXISTS cpg_edges;
                    DROP TABLE IF EXISTS cpg_commit_snapshots;
                    DROP TABLE IF EXISTS cpg_store_meta;
                    """
                )
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS cpg_store_meta (
                    key   TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS cpg_blob_cache (
                    blob_oid        TEXT PRIMARY KEY,
                    file_path       TEXT NOT NULL,
                    content_hash    TEXT NOT NULL,
                    cpg_json_zlib   BLOB NOT NULL,
                    ast_json_zlib   BLOB,
                    updated_at      INTEGER DEFAULT (strftime('%s', 'now'))
                );

                CREATE TABLE IF NOT EXISTS cpg_resource_cache (
                    blob_oid        TEXT PRIMARY KEY,
                    file_path       TEXT NOT NULL,
                    scan_json_zlib  BLOB NOT NULL,
                    updated_at      INTEGER DEFAULT (strftime('%s', 'now'))
                );

                CREATE TABLE IF NOT EXISTS cpg_edges (
                    source_symbol TEXT NOT NULL,
                    target_symbol TEXT NOT NULL,
                    edge_kind     TEXT NOT NULL,
                    source_blob   TEXT NOT NULL,
                    PRIMARY KEY (source_symbol, target_symbol, edge_kind)
                );

                CREATE TABLE IF NOT EXISTS cpg_commit_snapshots (
                    commit_oid          TEXT PRIMARY KEY,
                    file_blobs_json     TEXT NOT NULL,
                    resource_blobs_json TEXT DEFAULT '{}',
                    indexed_at          INTEGER DEFAULT (strftime('%s', 'now'))
                );

                CREATE INDEX IF NOT EXISTS idx_cpg_edges_source ON cpg_edges (source_symbol);
                CREATE INDEX IF NOT EXISTS idx_cpg_edges_target ON cpg_edges (target_symbol);
                CREATE INDEX IF NOT EXISTS idx_cpg_edges_blob ON cpg_edges (source_blob);
                """
            )
            conn.execute(
                "INSERT OR REPLACE INTO cpg_store_meta (key, value) VALUES ('schema_version', ?)",
                (str(self.SCHEMA_VERSION),),
            )

    def get_blob_flow(self, blob_oid: str) -> tuple[list[CfgNode], list[CfgEdge], list[DfgEdge]] | None:
        """Load and decompress intra-procedural CFG/DFG flow data for a cached blob."""
        conn = self._get_conn()
        cursor = conn.cursor()
        cursor.execute("SELECT cpg_json_zlib FROM cpg_blob_cache WHERE blob_oid = ?", (blob_oid,))
        row = cursor.fetchone()
        if not row:
            return None
        try:
            data = json.loads(zlib.decompress(row[0]).decode("utf-8"))
            return (
                [CfgNode.from_dict(n) for n in data.get("cfg_nodes", [])],
                [CfgEdge.from_dict(e) for e in data.get("cfg_edges", [])],
                [DfgEdge.from_dict(e) for e in data.get("dfg_edges", [])],
            )
        except Exception:
            return None

    def get_blob_cpg(
        self,
        blob_oid: str,
        ast_info_cls: Any = None,
        *,
        lazy_flow: bool = True,
    ) -> FileCpg | None:
        conn = self._get_conn()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT ast_json_zlib, cpg_json_zlib FROM cpg_blob_cache WHERE blob_oid = ?",
            (blob_oid,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        ast_zlib, flow_zlib = row[0], row[1]
        if ast_zlib is not None:
            try:
                ast_data = json.loads(zlib.decompress(ast_zlib).decode("utf-8"))
                ast_raw = ast_data.get("ast_info", {})
                if ast_info_cls and hasattr(ast_info_cls, "from_dict") and isinstance(ast_raw, dict):
                    ast_info = ast_info_cls.from_dict(ast_raw)
                else:
                    ast_info = ast_raw
                if lazy_flow:
                    return FileCpg(
                        file_path=ast_data["file_path"],
                        blob_oid=ast_data["blob_oid"],
                        content_hash=ast_data["content_hash"],
                        ast_info=ast_info,
                        _flow_loader=lambda oid=blob_oid: self.get_blob_flow(oid),
                    )
                flow_loaded = self.get_blob_flow(blob_oid)
                nodes, edges, dfg = flow_loaded if flow_loaded is not None else ([], [], [])
                return FileCpg(
                    file_path=ast_data["file_path"],
                    blob_oid=ast_data["blob_oid"],
                    content_hash=ast_data["content_hash"],
                    ast_info=ast_info,
                    cfg_nodes=nodes,
                    cfg_edges=edges,
                    dfg_edges=dfg,
                )
            except Exception:
                return None

        try:
            decompressed = zlib.decompress(flow_zlib).decode("utf-8")
            data = json.loads(decompressed)
            return FileCpg.from_dict(data, ast_info_cls=ast_info_cls)
        except Exception:
            return None

    def put_blob_cpg(self, blob_oid: str, file_path: str, cpg: FileCpg) -> None:
        conn = self._get_conn()
        ast_compressed = zlib.compress(json.dumps(cpg.to_ast_dict()).encode("utf-8"))
        flow_compressed = zlib.compress(json.dumps(cpg.to_flow_dict()).encode("utf-8"))
        with conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO cpg_blob_cache
                    (blob_oid, file_path, content_hash, cpg_json_zlib, ast_json_zlib, updated_at)
                VALUES (?, ?, ?, ?, ?, strftime('%s', 'now'))
                """,
                (blob_oid, file_path, cpg.content_hash, flow_compressed, ast_compressed),
            )

    def get_resource_scan(self, blob_oid: str) -> dict[str, Any] | None:
        """Retrieve cached non-Python resource scan dictionary by Git Blob OID."""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT scan_json_zlib FROM cpg_resource_cache WHERE blob_oid = ?",
            (blob_oid,),
        ).fetchone()
        if not row:
            return None
        try:
            return json.loads(zlib.decompress(row[0]).decode("utf-8"))
        except Exception:
            return None

    def put_resource_scan(self, blob_oid: str, file_path: str, scan_dict: dict[str, Any]) -> None:
        """Store compressed non-Python resource scan payload in CAS."""
        conn = self._get_conn()
        compressed = zlib.compress(json.dumps(scan_dict).encode("utf-8"))
        with conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO cpg_resource_cache (blob_oid, file_path, scan_json_zlib, updated_at)
                VALUES (?, ?, ?, strftime('%s', 'now'))
                """,
                (blob_oid, file_path, compressed),
            )

    def get_last_edges_commit(self) -> str | None:
        """Return the commit OID whose edges currently reside cleanly in cpg_edges, if any."""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT value FROM cpg_store_meta WHERE key = 'last_edges_commit_oid'"
        ).fetchone()
        if not row or not row[0]:
            return None
        return row[0]

    def set_last_edges_commit(self, commit_oid: str | None) -> None:
        """Record or clear the commit OID associated with persisted cpg_edges."""
        conn = self._get_conn()
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO cpg_store_meta (key, value) VALUES ('last_edges_commit_oid', ?)",
                (commit_oid or "",),
            )

    def put_edges(self, edges: list[CpgEdge]) -> None:
        if not edges:
            return
        conn = self._get_conn()
        with conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO cpg_edges (source_symbol, target_symbol, edge_kind, source_blob)
                VALUES (?, ?, ?, ?)
                """,
                [(e.source_symbol, e.target_symbol, e.edge_kind, e.source_blob) for e in edges],
            )

    def get_edges(
        self,
        source_symbol: str | None = None,
        target_symbol: str | None = None,
        edge_kind: str | None = None,
    ) -> list[CpgEdge]:
        conn = self._get_conn()
        query = "SELECT source_symbol, target_symbol, edge_kind, source_blob FROM cpg_edges WHERE 1=1"
        params: list[Any] = []
        if source_symbol:
            query += " AND source_symbol = ?"
            params.append(source_symbol)
        if target_symbol:
            query += " AND target_symbol = ?"
            params.append(target_symbol)
        if edge_kind:
            query += " AND edge_kind = ?"
            params.append(edge_kind)

        cursor = conn.cursor()
        cursor.execute(query, params)
        return [
            CpgEdge(source_symbol=r[0], target_symbol=r[1], edge_kind=r[2], source_blob=r[3])
            for r in cursor.fetchall()
        ]

    def delete_edges_by_source_blob(self, source_blob: str) -> None:
        conn = self._get_conn()
        with conn:
            conn.execute("DELETE FROM cpg_edges WHERE source_blob = ?", (source_blob,))

    def replace_repo_edges(self, edges: list[CpgEdge], active_blobs: set[str]) -> None:
        """Remove edges from obsolete blobs and upsert current graph edges atomically."""
        conn = self._get_conn()
        with conn:
            existing_blobs = {
                row[0] for row in conn.execute("SELECT DISTINCT source_blob FROM cpg_edges")
            }
            stale_blobs = existing_blobs - active_blobs
            if stale_blobs:
                conn.executemany(
                    "DELETE FROM cpg_edges WHERE source_blob = ?",
                    [(b,) for b in stale_blobs],
                )
            if edges:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO cpg_edges (source_symbol, target_symbol, edge_kind, source_blob)
                    VALUES (?, ?, ?, ?)
                    """,
                    [(e.source_symbol, e.target_symbol, e.edge_kind, e.source_blob) for e in edges],
                )

    def get_commit_snapshot(self, commit_oid: str) -> dict[str, str] | None:
        conn = self._get_conn()
        cursor = conn.cursor()
        cursor.execute("SELECT file_blobs_json FROM cpg_commit_snapshots WHERE commit_oid = ?", (commit_oid,))
        row = cursor.fetchone()
        if not row:
            return None
        try:
            return json.loads(row[0])
        except Exception:
            return None

    def get_commit_resource_snapshot(self, commit_oid: str) -> dict[str, str] | None:
        """Retrieve cached non-Python resource path -> blob_oid map for commit_oid."""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT resource_blobs_json FROM cpg_commit_snapshots WHERE commit_oid = ?",
            (commit_oid,),
        ).fetchone()
        if not row or not row[0]:
            return None
        try:
            return json.loads(row[0])
        except Exception:
            return None

    def put_commit_snapshot(
        self,
        commit_oid: str,
        file_blobs: dict[str, str],
        resource_blobs: dict[str, str] | None = None,
    ) -> None:
        conn = self._get_conn()
        with conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO cpg_commit_snapshots
                    (commit_oid, file_blobs_json, resource_blobs_json, indexed_at)
                VALUES (?, ?, ?, strftime('%s', 'now'))
                """,
                (commit_oid, json.dumps(file_blobs), json.dumps(resource_blobs or {})),
            )

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def __del__(self) -> None:
        # Release the sqlite file handle deterministically (CPython refcounting)
        # so the db file is not locked after the owner goes out of scope.
        try:
            self.close()
        except Exception:
            pass

    def __enter__(self) -> CpgStore:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
