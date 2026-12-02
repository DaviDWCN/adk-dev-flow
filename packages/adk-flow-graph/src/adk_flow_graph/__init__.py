"""adk-flow-graph: Code graph, impact analysis, and AST audit for adk-dev-flow.

This package provides static code understanding capabilities that can be
used independently of the full pipeline.
"""

from __future__ import annotations

__version__ = "0.1.0"

from .protocols import CodeGraphProtocol, audit_ast_diff

__all__ = [
    "CodeGraphProtocol",
    "audit_ast_diff",
]
