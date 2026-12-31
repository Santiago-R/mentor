"""Stdlib-only client for discovering, spawning, and pushing state to a LocalPane server."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import subprocess
import threading
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import Any

from localpane.store import (
    HistoryStore,
    PushResult,
    ServerInfo,
    cache_root,
    pid_alive,
    read_server_state,
    server_state_path,
)

__all__ = ["PushError", "PushResult", "find_server", "push", "spawn_detached"]


class PushError(RuntimeError):
    """Raised when a running LocalPane server rejects a pushed payload."""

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
    key: str = "default",
    cache_dir: Path | str | None = None,
    timeout: float = 2.0,
) -> ServerInfo | None:
    root = cache_root(app, cache_dir=cache_dir)
    server_file = server_state_path(root, key)
    existing = read_server_state(server_file)
    if existing is None:
        return None
    if existing.key == key and (existing.pid is None or pid_alive(existing.pid)):
        try:
            status, data = _loopback_json("GET", existing.port, "/api/state", timeout=timeout)
        except TimeoutError:
            return None
        except (OSError, http.client.HTTPException):
            pass
        else:
            if status == HTTPStatus.OK and isinstance(data, dict) and data.get("instance_key") == key:
                return existing
    server_file.unlink(missing_ok=True)
    return None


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
    dedup_key: Callable[[dict[str, Any]], str] | None = None,
    item_title: Callable[[dict[str, Any]], str] | None = None,
    history_limit: int = 1,
    cache_dir: Path | str | None = None,
    start_argv: list[str] | None = None,
    timeout: float = 5.0,
) -> PushResult:
    if not isinstance(payload, dict):
        raise ValueError("Payload must be a JSON object (dict).")

    root = cache_root(app, cache_dir=cache_dir)
    server_file = server_state_path(root, key)
    existing = find_server(app, key=key, cache_dir=cache_dir)
    if existing is not None:
        try:
            status, resp_data = _loopback_json(
                "POST",
                existing.port,
                "/api/state",
                body=payload,
                timeout=timeout,
            )
        except TimeoutError as exc:
            raise PushError(f"timed out pushing state to server on port {existing.port}") from exc
        except (OSError, http.client.HTTPException):
            server_file.unlink(missing_ok=True)
        else:
            if status == HTTPStatus.OK and isinstance(resp_data, dict) and resp_data.get("instance_key") == key:
                return PushResult(status="pushed", running=True, port=existing.port, url=existing.url, reused=True)
            detail = resp_data.get("detail") if isinstance(resp_data, dict) else str(resp_data or "")
            raise PushError(f"server rejected payload ({status}): {detail}", status_code=status)

    history = HistoryStore(
        root / "state.db",
        limit=history_limit,
        dedup_key=dedup_key,
        item_title=item_title,
    )
    history.record(store_key if store_key is not None else key, payload)
    if start_argv is not None:
        started = spawn_detached(start_argv)
        return PushResult(
            status="pushed",
            running=True,
            port=started["port"],
            url=started["url"],
            reused=bool(started.get("reused", False)),
        )
    return PushResult(status="saved", running=False)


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
    if not isinstance(parsed, dict) or "port" not in parsed or "url" not in parsed:
        _terminate_proc(proc)
        raise RuntimeError(f"detached server returned unexpected startup payload: {line}")
    if parsed.get("reused"):
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=2)
    return parsed
