"""Single-hub-per-app companion server on localhost with lazy stdlib-only client imports."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from localpane.client import PushError, find_server, push, start_detached, stop_server
    from localpane.server import LocalPane
    from localpane.store import PaneInstance, PushResult, ServerInfo, StartResult, cache_root, pane_id_for_key, pane_path

__all__ = [
    "LocalPane",
    "PaneInstance",
    "PushError",
    "PushResult",
    "ServerInfo",
    "StartResult",
    "cache_root",
    "find_server",
    "pane_id_for_key",
    "pane_path",
    "push",
    "start_detached",
    "stop_server",
]


def __getattr__(name: str) -> Any:
    if name in {"push", "find_server", "start_detached", "stop_server", "PushError", "PushResult"}:
        from localpane import client

        return getattr(client, name)
    if name in {"PaneInstance", "ServerInfo", "StartResult", "cache_root", "pane_id_for_key", "pane_path"}:
        from localpane import store

        return getattr(store, name)
    if name == "LocalPane":
        from localpane import server

        return server.LocalPane
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
