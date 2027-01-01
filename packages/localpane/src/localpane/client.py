"""Stdlib-only client for discovering, spawning, and pushing state to a LocalPane hub."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import subprocess
import threading
import webbrowser
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import Any

from localpane.store import (
    HistoryStore,
    PushResult,
    ServerInfo,
    cache_root,
    pane_path,
    read_server_state,
    server_state_path,
)

HEALTH_PATH = "/api/health"

__all__ = ["PushError", "PushResult", "find_server", "push", "spawn_detached", "start_detached"]


class PushError(RuntimeError):
    """Raised when a running LocalPane hub rejects a pushed payload."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def _loopback_json(
    method: str,
    port: int,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 2.0,
) -> tuple[int, Any]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        encoded = json.dumps(body).encode("utf-8") if body is not None else None
        req_headers = dict(headers or {})
        if encoded is not None:
            req_headers.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=encoded, headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        if not raw:
            return resp.status, None
        try:
            return resp.status, json.loads(raw)
        except json.JSONDecodeError:
            return resp.status, raw
    finally:
        conn.close()


def find_server(
    app: str,
    *,
    cache_dir: Path | str | None = None,
    timeout: float = 2.0,
) -> ServerInfo | None:
    root = cache_root(app, cache_dir=cache_dir)
    server_file = server_state_path(root)
    existing = read_server_state(server_file)
    if existing is None:
        return None
    if existing.app == app:
        try:
            status, data = _loopback_json("GET", existing.port, HEALTH_PATH, timeout=timeout)
        except TimeoutError:
            return None
        except (OSError, http.client.HTTPException):
            pass
        else:
            if status == HTTPStatus.OK and isinstance(data, dict) and data.get("app") == app:
                return existing
    server_file.unlink(missing_ok=True)
    return None


def _find_matching_server(app: str, *, port: int = 0, cache_dir: Path | str | None = None) -> ServerInfo | None:
    existing = find_server(app, cache_dir=cache_dir)
    if existing is not None and port != 0 and existing.port != port:
        raise RuntimeError(f"server for app {app!r} is already running on port {existing.port}")
    return existing


def _terminate_proc(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=2)


def _read_stream_bounded(stream: Any, *, timeout: float = 2.0) -> str:
    box: dict[str, str] = {}

    def _reader() -> None:
        try:
            box["data"] = stream.read()
        except OSError:
            box["data"] = ""

    thread = threading.Thread(target=_reader, daemon=True)
    thread.start()
    thread.join(timeout=timeout)
    return box.get("data", "").strip()


def push(
    app: str,
    payload: dict[str, Any],
    *,
    key: str = "default",
    store_key: str | None = None,
    meta: dict[str, Any] | None = None,
    migrate_from: str | None = None,
    dedup_key: Callable[[dict[str, Any]], str] | None = None,
    item_title: Callable[[dict[str, Any]], str] | None = None,
    history_limit: int = 1,
    port: int = 0,
    cache_dir: Path | str | None = None,
    start_argv: list[str] | None = None,
    timeout: float = 5.0,
) -> PushResult:
    if not isinstance(payload, dict):
        raise ValueError("Payload must be a JSON object (dict).")

    root = cache_root(app, cache_dir=cache_dir)
    server_file = server_state_path(root)
    history = HistoryStore(
        root / "state.db",
        limit=history_limit,
        dedup_key=dedup_key,
        item_title=item_title,
    )
    existing = _find_matching_server(app, port=port, cache_dir=cache_dir)
    instance = history.register_instance(key, store_key=store_key, meta=meta, migrate_from=migrate_from)
    ppath = pane_path(instance.pane_id)

    if existing is not None:
        try:
            status, resp_data = _loopback_json(
                "POST",
                existing.port,
                f"{ppath}api/state",
                body=payload,
                timeout=timeout,
            )
        except TimeoutError as exc:
            raise PushError(f"timed out pushing state to server on port {existing.port}") from exc
        except (OSError, http.client.HTTPException):
            server_file.unlink(missing_ok=True)
        else:
            if status == HTTPStatus.OK and isinstance(resp_data, dict) and resp_data.get("pane_id") == instance.pane_id:
                return PushResult(
                    status="pushed",
                    running=True,
                    port=existing.port,
                    path=ppath,
                    url=f"http://127.0.0.1:{existing.port}{ppath}",
                    reused=True,
                )
            detail = resp_data.get("detail") if isinstance(resp_data, dict) else str(resp_data or "")
            raise PushError(f"server rejected payload ({status}): {detail}", status_code=status)

    history.record(instance.store_key, payload)
    if start_argv is not None:
        started = spawn_detached(start_argv)
        bound_port = int(started["port"])
        return PushResult(
            status="pushed",
            running=True,
            port=bound_port,
            path=ppath,
            url=f"http://127.0.0.1:{bound_port}{ppath}",
            reused=bool(started.get("reused", False)),
        )
    return PushResult(status="saved", running=False, path=ppath)


def spawn_detached(argv: list[str], *, timeout: float = 10.0) -> dict[str, Any]:
    popen_kwargs: dict[str, Any] = {
        "env": {**os.environ, "_LOCALPANE_DETACHED": "1"},
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(argv, **popen_kwargs)
    assert proc.stdout is not None and proc.stderr is not None
    result_box: dict[str, str] = {}
    ready = threading.Event()

    def _read_first_line() -> None:
        try:
            result_box["line"] = proc.stdout.readline()  # type: ignore[union-attr]
        except OSError:
            result_box["line"] = ""
        finally:
            ready.set()

    threading.Thread(target=_read_first_line, daemon=True).start()
    if not ready.wait(timeout=timeout):
        _terminate_proc(proc)
        with contextlib.suppress(OSError):
            proc.stdout.close()
        with contextlib.suppress(OSError):
            proc.stderr.close()
        raise RuntimeError(f"detached server did not become ready within {timeout}s")

    line = result_box.get("line", "").strip()
    stderr_text = ""
    if not line:
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=2)
        stderr_text = _read_stream_bounded(proc.stderr, timeout=2.0)
        _terminate_proc(proc)
    with contextlib.suppress(OSError):
        proc.stdout.close()
    with contextlib.suppress(OSError):
        proc.stderr.close()

    if not line:
        detail = stderr_text or f"exit code {proc.poll()}"
        raise RuntimeError(f"detached server failed to start: {detail}")
    try:
        parsed = json.loads(line)
    except json.JSONDecodeError as exc:
        _terminate_proc(proc)
        raise RuntimeError(f"detached server returned invalid startup JSON: {line}") from exc
    if not isinstance(parsed, dict) or "port" not in parsed:
        _terminate_proc(proc)
        raise RuntimeError(f"detached server returned unexpected startup payload: {line}")
    if parsed.get("reused"):
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=2)
    return parsed


def start_detached(
    app: str,
    argv: list[str],
    *,
    key: str = "default",
    store_key: str | None = None,
    meta: dict[str, Any] | None = None,
    migrate_from: str | None = None,
    history_limit: int = 1,
    port: int = 0,
    cache_dir: Path | str | None = None,
    open: bool = False,
    timeout: float = 10.0,
) -> dict[str, Any]:
    existing = _find_matching_server(app, port=port, cache_dir=cache_dir)
    root = cache_root(app, cache_dir=cache_dir)
    history = HistoryStore(root / "state.db", limit=history_limit)
    inst = history.register_instance(key, store_key=store_key, meta=meta, migrate_from=migrate_from)
    ppath = pane_path(inst.pane_id)

    if existing is not None:
        bound_port, reused = existing.port, True
    else:
        started = spawn_detached(argv, timeout=timeout)
        bound_port, reused = int(started["port"]), bool(started.get("reused", False))

    info: dict[str, Any] = {
        "port": bound_port,
        "path": ppath,
        "url": f"http://127.0.0.1:{bound_port}{ppath}",
        "reused": reused,
    }
    if open:
        webbrowser.open(info["url"])
    return info
