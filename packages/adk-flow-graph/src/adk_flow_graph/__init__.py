"""adk-flow-graph: Code graph, impact analysis, and AST audit for adk-dev-flow.

This package provides static code understanding capabilities that can be
used independently of the full pipeline.
"""

from __future__ import annotations

__version__ = "0.1.0"

from .ast_graph import (
    AstDiffReport,
    CodeGraph,
    ImpactReport,
    SymbolDef,
    SymbolKind,
    SymbolVisitor,
    audit_ast_diff,
    generate_skeleton,
)
from .protocols import CodeGraphProtocol

__all__ = [
    "CodeGraphProtocol",
    "CodeGraph",
    "ImpactReport",
    "AstDiffReport",
    "SymbolDef",
    "SymbolKind",
    "SymbolVisitor",
    "audit_ast_diff",
    "generate_skeleton",
]
