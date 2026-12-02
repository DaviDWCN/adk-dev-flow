"""Backward-compatible re-export of resource graph from adk-flow-graph."""

from adk_flow_graph.resource_graph import (
    ResourceScanResult,
    is_scannable_resource,
    scan_resource_file,
)

__all__ = [
    "ResourceScanResult",
    "is_scannable_resource",
    "scan_resource_file",
]
