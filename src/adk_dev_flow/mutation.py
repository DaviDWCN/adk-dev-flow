"""Backward-compatible re-export. Implementation lives in adk-flow-mutation."""

from adk_flow_mutation.mutation import (
    AstMutationEngine,
    BinaryOpMutator,
    ConstantReplacementMutator,
    InvertComparisonMutator,
    Mutant,
    MutationReport,
    ReturnReplacementMutator,
    StatementDeletionMutator,
    evaluate_test_against_mutants,
    evaluate_test_against_mutants_sync,
    parse_changed_lines_from_unified_diff,
)

__all__ = [
    "AstMutationEngine",
    "BinaryOpMutator",
    "ConstantReplacementMutator",
    "InvertComparisonMutator",
    "Mutant",
    "MutationReport",
    "ReturnReplacementMutator",
    "StatementDeletionMutator",
    "evaluate_test_against_mutants",
    "evaluate_test_against_mutants_sync",
    "parse_changed_lines_from_unified_diff",
]
