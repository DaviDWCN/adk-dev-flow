"""Per-run values that used to be closed over by the nested ADK nodes."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class RunScope:
    """One workflow build: store, forge, and the verification record the nodes share."""

    repo_root: Path
    store: Any
    forge: Any
    run_id: str
    human_hint: str | None = None
    verification: dict[str, Any] = field(default_factory=dict)
    pipeline: Any = None
