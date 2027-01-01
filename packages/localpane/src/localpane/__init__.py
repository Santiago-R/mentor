"""Single-hub-per-app companion server on localhost with lazy stdlib-only client imports."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from localpane.client import PushError, PushResult, find_server, push, spawn_detached, start_detached
    from localpane.server import LocalPane
    from localpane.store import PaneInstance, ServerInfo, cache_root, pane_id_for_key, pane_path

__all__ = [
    "LocalPane",
    "PaneInstance",
    "PushError",
    "PushResult",
    "ServerInfo",
    "cache_root",
    "find_server",
    "pane_id_for_key",
    "pane_path",
    "push",
    "spawn_detached",
    "start_detached",
]


def __getattr__(name: str) -> Any:
    if name in {"push", "find_server", "spawn_detached", "start_detached", "PushError", "PushResult"}:
        from localpane import client

        return getattr(client, name)
    if name in {"PaneInstance", "ServerInfo", "cache_root", "pane_id_for_key", "pane_path"}:
        from localpane import store

        return getattr(store, name)
    if name == "LocalPane":
        from localpane import server

        return server.LocalPane
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
