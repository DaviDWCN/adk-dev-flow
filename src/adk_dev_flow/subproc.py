"""Backward-compatible re-export. Implementation lives in adk-flow-sandbox."""

from adk_flow_sandbox.subproc import (
    CommandResult,
    no_window_kwargs,
    run_subprocess_safe,
    run_subprocess_sync,
)

__all__ = [
    "CommandResult",
    "no_window_kwargs",
    "run_subprocess_safe",
    "run_subprocess_sync",
]
