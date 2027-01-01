"""Stdlib-only cache paths, server discovery state, locking, and SQLite pane history."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ServerInfo:
    port: int
    app: str
    pid: int | None = None


@dataclass(frozen=True)
class PaneInstance:
    pane_id: str
    key: str
    store_key: str
    meta: dict[str, Any]


@dataclass(frozen=True)
class PushResult:
    status: str
    running: bool
    port: int | None = None
    path: str | None = None
    url: str | None = None
    reused: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


def pane_id_for_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


def pane_path(pane_id: str) -> str:
    return f"/p/{pane_id}/"


def cache_root(app: str, *, cache_dir: Path | str | None = None) -> Path:
    if cache_dir is not None:
        return Path(cache_dir).expanduser()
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


def server_state_path(cache_dir: Path) -> Path:
    return cache_dir / "server.json"


@contextlib.contextmanager
def server_lock(cache_dir: Path) -> Iterator[None]:
    cache_dir.mkdir(parents=True, exist_ok=True)
    lock_path = cache_dir / "server.lock"
    with lock_path.open("a+b") as fh:
        if os.name == "nt":
            import msvcrt

            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                fh.write(b"\0")
                fh.flush()
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def read_server_state(server_file: Path) -> ServerInfo | None:
    if not server_file.is_file():
        return None
    try:
        data = json.loads(server_file.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        port, app = data["port"], data["app"]
        pid = data.get("pid")
        if type(port) is not int or not (1 <= port <= 65535):
            return None
        if not isinstance(app, str):
            return None
        if pid is not None and type(pid) is not int:
            return None
        return ServerInfo(port=port, app=app, pid=pid)
    except (OSError, KeyError, json.JSONDecodeError):
        return None


def cleanup_server_state(server_file: Path, port: int, *, pid: int | None = None) -> None:
    try:
        data = json.loads(server_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if isinstance(data, dict) and data.get("port") == port and (pid is None or data.get("pid") in (None, pid)):
        server_file.unlink(missing_ok=True)


class HistoryStore:
    """WAL-mode SQLite store for registered pane instances and bounded payload history."""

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
        self._schema_ready = False

    @contextlib.contextmanager
    def _tx(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        needs_init = not self._schema_ready or not self.db_path.exists()
        if needs_init:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            if needs_init:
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
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS instances (
                        pane_id TEXT PRIMARY KEY,
                        key TEXT NOT NULL UNIQUE,
                        store_key TEXT NOT NULL,
                        meta_json TEXT NOT NULL,
                        updated_ns INTEGER NOT NULL
                    )
                    """
                )
                self._schema_ready = True
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield conn
            except BaseException:
                if conn.in_transaction:
                    conn.rollback()
                raise
            else:
                if conn.in_transaction:
                    conn.commit()
        finally:
            conn.close()

    def register_instance(
        self,
        key: str,
        *,
        store_key: str | None = None,
        meta: dict[str, Any] | None = None,
        migrate_from: str | None = None,
    ) -> PaneInstance:
        pid = pane_id_for_key(key)
        sk = store_key if store_key is not None else key
        if migrate_from:
            self.migrate(migrate_from, sk)
        meta_dict = dict(meta) if meta is not None else {}
        with self._tx(write=True) as conn:
            conn.execute(
                """
                INSERT INTO instances (pane_id, key, store_key, meta_json, updated_ns)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (pane_id) DO UPDATE SET
                    key = excluded.key,
                    store_key = excluded.store_key,
                    meta_json = excluded.meta_json,
                    updated_ns = excluded.updated_ns
                """,
                (pid, key, sk, json.dumps(meta_dict), time.time_ns()),
            )
        return PaneInstance(pane_id=pid, key=key, store_key=sk, meta=meta_dict)

    def get_instance(self, pane_id: str) -> PaneInstance | None:
        if not pane_id or not self.db_path.is_file():
            return None
        with self._tx() as conn:
            row = conn.execute(
                "SELECT pane_id, key, store_key, meta_json FROM instances WHERE pane_id = ?",
                (pane_id,),
            ).fetchone()
        if row is None:
            return None
        meta = json.loads(row["meta_json"])
        if not isinstance(meta, dict):
            raise ValueError("stored instance metadata must be a JSON object")
        return PaneInstance(
            pane_id=str(row["pane_id"]),
            key=str(row["key"]),
            store_key=str(row["store_key"]),
            meta=meta,
        )

    def _trim(self, conn: sqlite3.Connection, store_key: str) -> None:
        conn.execute(
            """
            DELETE FROM items
            WHERE store_key = ? AND dedup_key NOT IN (
                SELECT dedup_key FROM items
                WHERE store_key = ?
                ORDER BY updated_ns DESC, rowid DESC
                LIMIT ?
            )
            """,
            (store_key, store_key, self.limit),
        )

    def _meta_rows(self, conn: sqlite3.Connection, store_key: str) -> list[dict[str, str]]:
        rows = conn.execute(
            "SELECT id, title, saved_at FROM items WHERE store_key = ? ORDER BY updated_ns DESC, rowid DESC",
            (store_key,),
        ).fetchall()
        return [{"id": str(r["id"]), "title": str(r["title"]), "saved_at": str(r["saved_at"])} for r in rows]

    def read(self, store_key: str, entry_id: str = "") -> tuple[dict[str, Any] | None, str, list[dict[str, str]]]:
        if not self.db_path.is_file():
            return None, "", []
        with self._tx() as conn:
            meta = self._meta_rows(conn, store_key)
            if not meta:
                return None, "", meta
            target_id = entry_id if entry_id else meta[0]["id"]
            if entry_id and not any(m["id"] == entry_id for m in meta):
                return None, "", meta
            row = conn.execute(
                "SELECT payload_json FROM items WHERE store_key = ? AND id = ?",
                (store_key, target_id),
            ).fetchone()
            if row is None:
                return None, "", meta
        payload = json.loads(row["payload_json"])
        if not isinstance(payload, dict):
            raise ValueError("stored payload must be a JSON object")
        return payload, target_id, meta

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
            dkey = uuid.uuid4().hex

        with self._tx(write=True) as conn:
            row = conn.execute(
                """
                INSERT INTO items (store_key, dedup_key, id, title, saved_at, updated_ns, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (store_key, dedup_key) DO UPDATE SET
                    title = excluded.title,
                    saved_at = excluded.saved_at,
                    updated_ns = excluded.updated_ns,
                    payload_json = excluded.payload_json
                RETURNING id
                """,
                (store_key, dkey, uuid.uuid4().hex, title, saved_at, now_ns, json.dumps(payload)),
            ).fetchone()
            assert row is not None
            entry_id = str(row["id"])
            self._trim(conn, store_key)
            meta = self._meta_rows(conn, store_key)
        return meta, entry_id

    def migrate(self, old_store_key: str, new_store_key: str) -> int:
        if not old_store_key or old_store_key == new_store_key or not self.db_path.is_file():
            return 0
        with self._tx() as conn:
            has_items = (
                conn.execute("SELECT 1 FROM items WHERE store_key = ? LIMIT 1", (old_store_key,)).fetchone() is not None
            )
            has_insts = (
                conn.execute("SELECT 1 FROM instances WHERE store_key = ? LIMIT 1", (old_store_key,)).fetchone()
                is not None
            )
            if not has_items and not has_insts:
                return 0
        with self._tx(write=True) as conn:
            cur = conn.execute(
                "UPDATE OR IGNORE items SET store_key = ? WHERE store_key = ?",
                (new_store_key, old_store_key),
            )
            moved = cur.rowcount if cur.rowcount >= 0 else 0
            conn.execute("DELETE FROM items WHERE store_key = ?", (old_store_key,))
            conn.execute("UPDATE instances SET store_key = ? WHERE store_key = ?", (new_store_key, old_store_key))
            self._trim(conn, new_store_key)
            return moved
