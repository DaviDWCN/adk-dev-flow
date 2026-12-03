"""Backward-compatible re-export of graph functionality from adk-flow-graph.

The implementation has moved to packages/adk-flow-graph.
This module exists so existing imports continue to work.
"""

from adk_flow_graph.ast_graph import (
    AstDiffReport,
    CfgEdge,
    CfgNode,
    CodeGraph,
    CpgBuilder,
    CpgEdge,
    CpgStore,
    DfgEdge,
    FileAstInfo,
    FileCpg,
    ImpactReport,
    SymbolDef,
    SymbolKind,
    SymbolVisitor,
    audit_ast_diff,
    cli_main,
    compute_content_hash,
    compute_git_blob_oid,
    generate_skeleton,
)

__all__ = [
    "AstDiffReport",
    "CfgEdge",
    "CfgNode",
    "CodeGraph",
    "CpgBuilder",
    "CpgEdge",
    "CpgStore",
    "DfgEdge",
    "FileAstInfo",
    "FileCpg",
    "ImpactReport",
    "SymbolDef",
    "SymbolKind",
    "SymbolVisitor",
    "audit_ast_diff",
    "cli_main",
    "compute_content_hash",
    "compute_git_blob_oid",
    "generate_skeleton",
]
