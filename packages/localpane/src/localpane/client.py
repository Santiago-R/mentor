"""Stdlib-only client for discovering and pushing state to a LocalPane server."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import Any

from localpane.store import (
    HistoryStore,
    PushResult,
    ServerInfo,
    cache_root,
    read_server_state,
    server_state_path,
)

__all__ = ["PushError", "PushResult", "find_server", "push"]


class PushError(RuntimeError):
    """Raised when a running LocalPane server rejects a pushed payload."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def find_server(
    app: str,
    *,
    key: str = "default",
    state_path: str = "/api/state",
    cache_dir: Path | str | None = None,
    cache_env_var: str | None = None,
) -> ServerInfo | None:
    root = cache_root(app, cache_dir=cache_dir, env_var=cache_env_var)
    server_file = server_state_path(root, key)
    existing = read_server_state(server_file)
    if existing is None or existing.key != key:
        server_file.unlink(missing_ok=True)
        return None
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{existing.port}{state_path}", timeout=0.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if resp.status == 200 and data.get("instanceKey") == key:
            return existing
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        pass
    server_file.unlink(missing_ok=True)
    return None


def push(
    app: str,
    payload: dict[str, Any],
    *,
    key: str = "default",
    store_key: str | None = None,
    state_path: str = "/api/state",
    dedup_key: Callable[[dict[str, Any]], str] | None = None,
    item_title: Callable[[dict[str, Any]], str] | None = None,
    history_limit: int = 1,
    cache_dir: Path | str | None = None,
    cache_env_var: str | None = None,
    db_name: str = "state.db",
    timeout: float = 5.0,
) -> PushResult:
    if not isinstance(payload, dict):
        raise ValueError("Payload must be a JSON object (dict).")

    root = cache_root(app, cache_dir=cache_dir, env_var=cache_env_var)
    server_file = server_state_path(root, key)
    existing = read_server_state(server_file)
    if existing is not None:
        if existing.key != key:
            server_file.unlink(missing_ok=True)
        else:
            req = urllib.request.Request(
                f"http://127.0.0.1:{existing.port}{state_path}",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    resp_data = json.loads(resp.read().decode("utf-8"))
                if resp_data.get("instanceKey") == key:
                    return PushResult(status="pushed", running=True, port=existing.port, url=existing.url)
                server_file.unlink(missing_ok=True)
            except urllib.error.HTTPError as exc:
                if exc.code not in (HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND, HTTPStatus.METHOD_NOT_ALLOWED):
                    detail = exc.read().decode("utf-8", errors="replace").strip()
                    raise PushError(f"server rejected payload ({exc.code}): {detail}", status_code=exc.code) from exc
                server_file.unlink(missing_ok=True)
            except (urllib.error.URLError, OSError, ValueError, TimeoutError):
                server_file.unlink(missing_ok=True)

    history = HistoryStore(
        root / db_name,
        limit=history_limit,
        dedup_key=dedup_key,
        item_title=item_title,
    )
    history.record(store_key if store_key is not None else key, payload)
    return PushResult(status="saved", running=False)
