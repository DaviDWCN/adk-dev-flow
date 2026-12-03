"""Backward-compatible re-export. Implementation lives in adk-flow-okf.

CLI: python -m adk_dev_flow.okf validate|query|schema|types
"""

from adk_flow_okf.okf import (
    TYPE_REGISTRY,
    DevSpecMeta,
    EngineeringRuleMeta,
    ReviewVerdictMeta,
    extract_doc_code_anchors,
    is_doc_consistency_skipped,
    iter_markdown_files,
    main,
    query_spec_coverage,
    query_zombie_runs,
    split_frontmatter,
    validate_code_doc_consistency,
    validate_repo,
    RETIRED_DOC_STATUSES,
)

__all__ = [
    "TYPE_REGISTRY",
    "DevSpecMeta",
    "EngineeringRuleMeta",
    "RETIRED_DOC_STATUSES",
    "ReviewVerdictMeta",
    "extract_doc_code_anchors",
    "is_doc_consistency_skipped",
    "iter_markdown_files",
    "main",
    "query_spec_coverage",
    "query_zombie_runs",
    "split_frontmatter",
    "validate_code_doc_consistency",
    "validate_repo",
]

if __name__ == "__main__":
    raise SystemExit(main())
