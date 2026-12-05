"""Backward-compatible re-export. Implementation lives in adk-flow-sandbox."""

from adk_flow_sandbox.guard import (
    OKF_WRITABLE_PATHS,
    PROTECTED_PATHS,
    evaluate_bash_command,
    evaluate_file_edit,
    is_path_under,
    is_protected_path,
    main,
    normalize_relative_path,
    strip_dot_slash,
)

__all__ = [
    "OKF_WRITABLE_PATHS",
    "PROTECTED_PATHS",
    "evaluate_bash_command",
    "evaluate_file_edit",
    "is_path_under",
    "is_protected_path",
    "main",
    "normalize_relative_path",
    "strip_dot_slash",
]

if __name__ == "__main__":
    main()
