"""Call-time lookup of services the application owns.

Workflow nodes call ``rt().run_subprocess_safe`` (and the other names below)
when they run, not when this package is imported. Tests that patch
``adk_dev_flow.workflow.<name>`` therefore still replace the implementation
the nodes see.
"""

from __future__ import annotations

from types import ModuleType

_host: ModuleType | None = None


def bind(module: ModuleType | None) -> ModuleType | None:
    """Register the module whose attributes nodes resolve at call time.

    Returns the previous module so a caller can restore it. ``None`` clears
    the binding.
    """
    global _host
    previous = _host
    _host = module
    return previous


def rt() -> ModuleType:
    if _host is None:
        raise RuntimeError(
            "adk_flow_workflow.host is unbound. "
            "Import adk_dev_flow.workflow, or call host.bind(module) first."
        )
    return _host
