"""Ephemeral companion server on localhost with lazy stdlib-only client imports."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from localpane.client import PushError, PushResult, find_server, push, spawn_detached
    from localpane.server import LocalPane
    from localpane.store import ServerInfo, cache_root

__all__ = [
    "LocalPane",
    "PushError",
    "PushResult",
    "ServerInfo",
    "cache_root",
    "find_server",
    "push",
    "spawn_detached",
]


def __getattr__(name: str) -> Any:
    if name in {"push", "find_server", "spawn_detached", "PushError", "PushResult"}:
        from localpane import client

        return getattr(client, name)
    if name in {"ServerInfo", "cache_root"}:
        from localpane import store

        return getattr(store, name)
    if name == "LocalPane":
        from localpane import server

        return server.LocalPane
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
