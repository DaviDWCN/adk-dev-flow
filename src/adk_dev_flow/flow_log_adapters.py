"""ADK-side adapters for flow logging (issue #15).

延迟导入约束：``tests/test_models_and_service.py`` 会向 ``sys.modules`` 注入假的
``google.adk`` 桩模块（没有 apps/plugins 子模块），因此本模块顶层禁止 import
google.*；插件类在工厂函数内首次使用时构建并缓存。FastMCP 侧的中间件在
mcp_server.py 内实现（本模块只管 ADK）。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from adk_dev_flow import flow_logging

__all__ = ["FlowLogPlugin", "make_adk_runner"]

_PLUGIN_CLS: type | None = None


def __getattr__(name: str) -> Any:
    """Lazy module-level export so ``FlowLogPlugin`` resolves without importing
    google.adk at module import time (keeps stubbed-ADK test isolation intact)."""
    if name == "FlowLogPlugin":
        return _get_plugin_cls()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _summarize_output(output: Any) -> Any:
    """Node output summary: keys + scalars only, never the full payload."""
    if output is None:
        return None
    if isinstance(output, dict):
        keys = sorted(str(key) for key in output.keys())[:100]
        scalars = {
            key: value
            for key, value in output.items()
            if isinstance(value, (str, int, float, bool))
        }
        if len(scalars) > 20:
            scalars = dict(list(scalars.items())[:20])
        return {"keys": keys, "scalars": scalars}
    return repr(output)[:2000]


def _get_plugin_cls() -> type:
    """Build FlowLogPlugin on first use (BasePlugin import must stay lazy)."""
    global _PLUGIN_CLS
    if _PLUGIN_CLS is None:
        try:
            from google.adk.plugins.base_plugin import BasePlugin
        except Exception as exc:  # stubbed-ADK environments
            raise RuntimeError(f"google.adk BasePlugin unavailable: {exc!r}") from exc

        class FlowLogPlugin(BasePlugin):
            """Emit node events and run completion into the flow log.

            已实测（2026-12-03，ADK 2.14.1）：插件回调抛异常会被
            ``PluginManager._run_callbacks`` 转成 RuntimeError 上抛并打断整个
            run（plugin_manager.py:343-349），所以每个回调整体 try/except——
            日志层永远不得改变流水线结果。永远返回 None。
            """

            def __init__(self, name: str = "flow_log_plugin") -> None:
                super().__init__(name)

            async def on_event_callback(
                self, *, invocation_context: Any, event: Any
            ) -> None:
                try:
                    node_info = getattr(event, "node_info", None)
                    path = (getattr(node_info, "path", "") or "") if node_info is not None else ""
                    error_code = getattr(event, "error_code", None)
                    if not path:
                        if error_code == "INVOCATION_ABORTED":
                            # 外部取消（flow_abort/task cancel）在 ADK 里只有这一个事件信号
                            flow_logging.emit("run.abort_event")
                        return None
                    if getattr(event, "partial", False) is True:
                        return None
                    if error_code:
                        flow_logging.emit(
                            "node.error",
                            level=logging.ERROR,
                            node_path=path,
                            error_code=str(error_code),
                            error_message=str(getattr(event, "error_message", "") or "")[:2000],
                        )
                        return None
                    flow_logging.emit(
                        "node.end",
                        node_path=path,
                        output=_summarize_output(getattr(event, "output", None)),
                    )
                except Exception:
                    pass
                return None

            async def after_run_callback(self, *, invocation_context: Any) -> None:
                try:
                    flow_logging.emit("run.end")
                except Exception:
                    pass
                return None

        _PLUGIN_CLS = FlowLogPlugin
    return _PLUGIN_CLS


def make_adk_runner(
    workflow: Any, session_service: Any, app_name: str = "adk_dev_flow"
) -> Any:
    """Build an ADK Runner with the flow-log plugin attached.

    真实 ADK：``App(name, root_agent, plugins=[...])`` + ``Runner(app=...)``
    （``Runner(plugins=...)`` 自 2.14.1 起弃用，实测触发 DeprecationWarning）。
    google.adk 桩环境：回退到旧签名且不挂插件。
    """
    try:
        from google.adk.apps.app import App
        from google.adk.runners import Runner
    except Exception:
        from google.adk import Runner as _LegacyRunner

        return _LegacyRunner(
            agent=workflow, app_name=app_name, session_service=session_service
        )
    plugin = _get_plugin_cls()()
    app = App(name=app_name, root_agent=workflow, plugins=[plugin])
    return Runner(app=app, session_service=session_service)

if TYPE_CHECKING:
    # Static-only binding so ruff sees the lazy __all__ export (F822); runtime
    # resolution still goes through __getattr__/_get_plugin_cls lazily.
    FlowLogPlugin = _get_plugin_cls
