"""Stdlib-only cache paths, server discovery state, and SQLite payload history."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ServerInfo:
    port: int
    url: str
    key: str

    def to_dict(self) -> dict[str, Any]:
        return {"port": self.port, "url": self.url, "key": self.key}


@dataclass(frozen=True)
class PushResult:
    status: str
    running: bool
    port: int | None = None
    url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"status": self.status, "running": self.running}
        if self.port is not None:
            data["port"] = self.port
        if self.url is not None:
            data["url"] = self.url
        return data


def cache_root(app: str, *, cache_dir: Path | str | None = None, env_var: str | None = None) -> Path:
    if cache_dir is not None:
        return Path(cache_dir).expanduser()
    if env_var:
        override = os.environ.get(env_var)
        if override:
            return Path(override).expanduser()
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / app
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / app
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / app


def write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.stem}-",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            fh.write(json.dumps(data, indent=2) + "\n")
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


def server_state_path(cache_dir: Path, key: str) -> Path:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
    return cache_dir / "servers" / f"{digest}.json"


def read_server_state(server_file: Path) -> ServerInfo | None:
    if not server_file.is_file():
        return None
    try:
        data = json.loads(server_file.read_text(encoding="utf-8"))
        port, url, key = data["port"], data["url"], data["key"]
        if not isinstance(port, int) or not isinstance(url, str) or not isinstance(key, str):
            raise ValueError("invalid server state")
        return ServerInfo(port=port, url=url, key=key)
    except (OSError, ValueError, KeyError, json.JSONDecodeError):
        server_file.unlink(missing_ok=True)
        return None


def cleanup_server_state(server_file: Path, port: int) -> None:
    try:
        data = json.loads(server_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if isinstance(data, dict) and data.get("port") == port:
        server_file.unlink(missing_ok=True)


class HistoryStore:
    """WAL-mode SQLite store for latest or bounded payload history."""

    def __init__(
        self,
        db_path: Path,
        *,
        limit: int = 1,
        dedup_key: Callable[[dict[str, Any]], str] | None = None,
        item_title: Callable[[dict[str, Any]], str] | None = None,
    ) -> None:
        self.db_path = db_path
        self.limit = max(1, limit)
        self.dedup_key = dedup_key
        self.item_title = item_title

    def _open(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS items (
                store_key TEXT NOT NULL,
                dedup_key TEXT NOT NULL,
                id TEXT NOT NULL,
                title TEXT NOT NULL,
                saved_at TEXT NOT NULL,
                updated_ns INTEGER NOT NULL,
                payload_json TEXT NOT NULL,
                PRIMARY KEY (store_key, dedup_key)
            )
            """
        )
        return conn

    def read(self, store_key: str, entry_id: str = "") -> tuple[dict[str, Any] | None, str, list[dict[str, str]]]:
        with contextlib.closing(self._open()) as conn:
            rows = conn.execute(
                "SELECT id, title, saved_at, payload_json FROM items WHERE store_key = ? ORDER BY updated_ns DESC",
                (store_key,),
            ).fetchall()
        meta = [{"id": r["id"], "title": r["title"], "savedAt": r["saved_at"]} for r in rows]
        if not rows:
            return None, "", meta
        target = next((r for r in rows if r["id"] == entry_id), None) if entry_id else rows[0]
        if target is None:
            return None, "", meta
        return json.loads(target["payload_json"]), str(target["id"]), meta

    def record(self, store_key: str, payload: dict[str, Any]) -> tuple[list[dict[str, str]], str]:
        now_ns = time.time_ns()
        saved_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        title = (
            self.item_title(payload)
            if self.item_title is not None
            else str(payload.get("title") or "State").strip() or "State"
        )
        if self.dedup_key is not None:
            dkey = self.dedup_key(payload)
        elif self.limit == 1:
            dkey = "latest"
        else:
            dkey = str(now_ns)

        with contextlib.closing(self._open()) as conn, conn:
            row = conn.execute(
                "SELECT id FROM items WHERE store_key = ? AND dedup_key = ?",
                (store_key, dkey),
            ).fetchone()
            entry_id = str(row["id"]) if row else str(now_ns)
            conn.execute(
                """
                INSERT INTO items (store_key, dedup_key, id, title, saved_at, updated_ns, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (store_key, dedup_key) DO UPDATE SET
                    title = excluded.title,
                    saved_at = excluded.saved_at,
                    updated_ns = excluded.updated_ns,
                    payload_json = excluded.payload_json
                """,
                (store_key, dkey, entry_id, title, saved_at, now_ns, json.dumps(payload)),
            )
            conn.execute(
                """
                DELETE FROM items
                WHERE store_key = ? AND dedup_key NOT IN (
                    SELECT dedup_key FROM items
                    WHERE store_key = ?
                    ORDER BY updated_ns DESC
                    LIMIT ?
                )
                """,
                (store_key, store_key, self.limit),
            )
            rows = conn.execute(
                "SELECT id, title, saved_at FROM items WHERE store_key = ? ORDER BY updated_ns DESC",
                (store_key,),
            ).fetchall()
        return [{"id": r["id"], "title": r["title"], "savedAt": r["saved_at"]} for r in rows], entry_id
