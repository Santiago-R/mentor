#!/usr/bin/env python3
"""Read-only local Lesson Workspace server and lesson pusher.

`push` validates a lesson JSON (from a file or stdin), POSTs it directly to a
running checkout server, or stores it in the local SQLite cache if stopped.

`serve` binds a loopback HTTP server backed by Starlette, Uvicorn, and
sse-starlette, serving static frontend assets, raw repository files, and Git
diffs.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from http import HTTPStatus
from pathlib import Path
from typing import Any

REPO_ROOT_DIR = Path(__file__).resolve().parents[3]
if str(REPO_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT_DIR))

import mentor_common as mc  # noqa: E402

VENV_DIR = REPO_ROOT_DIR / ".venv"
VENV_PYTHON = VENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
ASSETS_DIR = Path(__file__).resolve().with_name("workspace")
VENDOR_DIR = ASSETS_DIR / "vendor"
REQUIRED_VENDOR_ASSETS = (
    "diff2html.min.css",
    "diff2html-ui.min.js",
    "hljs-dark.min.css",
    "hljs-light.min.css",
)
MAX_FILE_BYTES = 512 * 1024
MAX_HISTORY_ENTRIES = 15
DEFAULT_IDLE_TIMEOUT_SECONDS = 1200.0
LOCAL_ORIGINS = ("http://127.0.0.1:", "http://localhost:")


def emit_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload), flush=True)


def lesson_repo_key(repo_root: Path) -> str:
    ident = mc.repo_identity(repo_root)
    if ident and ident["root_short"]:
        return f"git:{ident['root_short']}"
    canonical = ident["canonical_dir"] if ident else repo_root.resolve()
    return f"path:{hashlib.sha256(str(canonical).encode('utf-8')).hexdigest()[:8]}"


def server_state_path(repo_root: Path) -> Path:
    digest = hashlib.sha256(str(repo_root.resolve()).encode("utf-8")).hexdigest()[:12]
    return mc.cache_root() / "servers" / f"{digest}.json"


def read_server_state(server_file: Path) -> dict[str, Any] | None:
    if not server_file.is_file():
        return None
    try:
        data = json.loads(server_file.read_text(encoding="utf-8"))
        port, url, repo = data["port"], data["url"], data["repo"]
        if not isinstance(port, int) or not isinstance(url, str) or not isinstance(repo, str):
            raise ValueError("invalid server state")
        return {"port": port, "url": url, "repo": repo}
    except (OSError, ValueError, KeyError, json.JSONDecodeError):
        server_file.unlink(missing_ok=True)
        return None


def find_running_server(server_file: Path, repo_root: Path) -> dict[str, Any] | None:
    existing = read_server_state(server_file)
    if existing is None or existing["repo"] != str(repo_root):
        server_file.unlink(missing_ok=True)
        return None
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{existing['port']}/api/lesson", timeout=0.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if resp.status == 200 and data.get("repoRoot") == str(repo_root):
            return existing
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        pass
    server_file.unlink(missing_ok=True)
    return None


def cleanup_server_state(server_file: Path, port: int) -> None:
    try:
        data = json.loads(server_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if isinstance(data, dict) and data.get("port") == port:
        server_file.unlink(missing_ok=True)


def open_history_db() -> sqlite3.Connection:
    db_path = mc.cache_root() / "lessons.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS lessons (
            repo_key TEXT NOT NULL,
            title_norm TEXT NOT NULL,
            id TEXT NOT NULL,
            title TEXT NOT NULL,
            saved_at TEXT NOT NULL,
            updated_ns INTEGER NOT NULL,
            lesson_json TEXT NOT NULL,
            PRIMARY KEY (repo_key, title_norm)
        )
        """
    )
    return conn


def read_lesson_history(repo_key: str, entry_id: str = "") -> tuple[dict[str, Any] | None, str, list[dict[str, str]]]:
    with contextlib.closing(open_history_db()) as conn:
        rows = conn.execute(
            "SELECT id, title, saved_at, lesson_json FROM lessons WHERE repo_key = ? ORDER BY updated_ns DESC",
            (repo_key,),
        ).fetchall()
    meta = [{"id": r["id"], "title": r["title"], "savedAt": r["saved_at"]} for r in rows]
    if not rows:
        return None, "", meta
    target = next((r for r in rows if r["id"] == entry_id), None) if entry_id else rows[0]
    if target is None:
        return None, "", meta
    return json.loads(target["lesson_json"]), str(target["id"]), meta


def record_history(repo_key: str, lesson: dict[str, Any]) -> tuple[list[dict[str, str]], str]:
    title = str(lesson.get("title") or "Lesson").strip() or "Lesson"
    title_norm = title.lower()
    saved_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    now_ns = time.time_ns()
    with contextlib.closing(open_history_db()) as conn, conn:
        row = conn.execute(
            "SELECT id FROM lessons WHERE repo_key = ? AND title_norm = ?",
            (repo_key, title_norm),
        ).fetchone()
        entry_id = str(row["id"]) if row else str(now_ns)
        conn.execute(
            """
            INSERT INTO lessons (repo_key, title_norm, id, title, saved_at, updated_ns, lesson_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (repo_key, title_norm) DO UPDATE SET
                title = excluded.title,
                saved_at = excluded.saved_at,
                updated_ns = excluded.updated_ns,
                lesson_json = excluded.lesson_json
            """,
            (repo_key, title_norm, entry_id, title, saved_at, now_ns, json.dumps(lesson)),
        )
        conn.execute(
            """
            DELETE FROM lessons
            WHERE repo_key = ? AND title_norm NOT IN (
                SELECT title_norm FROM lessons
                WHERE repo_key = ?
                ORDER BY updated_ns DESC
                LIMIT ?
            )
            """,
            (repo_key, repo_key, MAX_HISTORY_ENTRIES),
        )
        rows = conn.execute(
            "SELECT id, title, saved_at FROM lessons WHERE repo_key = ? ORDER BY updated_ns DESC",
            (repo_key,),
        ).fetchall()
    return [{"id": r["id"], "title": r["title"], "savedAt": r["saved_at"]} for r in rows], entry_id


def resolve_repo_path(repo_root: Path, rel_path: str) -> tuple[Path | None, str | None]:
    try:
        target = (repo_root / rel_path).resolve()
    except OSError:
        return None, None
    if not target.is_relative_to(repo_root):
        return None, None
    rel_obj = target.relative_to(repo_root)
    if ".git" in rel_obj.parts:
        return None, None
    return target, rel_obj.as_posix()


def check_vendor_assets() -> list[str]:
    return [name for name in REQUIRED_VENDOR_ASSETS if not (VENDOR_DIR / name).is_file()]


def ensure_venv_python() -> None:
    if VENV_PYTHON.is_file() and Path(sys.prefix).resolve() != VENV_DIR.resolve():
        script = str(Path(__file__).resolve())
        if os.name == "nt":
            sys.exit(subprocess.call([str(VENV_PYTHON), script, *sys.argv[1:]]))
        os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), script, *sys.argv[1:]])


def create_app(repo_root: Path, idle_timeout: float = DEFAULT_IDLE_TIMEOUT_SECONDS):
    from sse_starlette import EventSourceResponse, JSONServerSentEvent, ServerSentEvent
    from starlette.applications import Starlette
    from starlette.datastructures import MutableHeaders
    from starlette.exceptions import HTTPException
    from starlette.middleware import Middleware
    from starlette.middleware.trustedhost import TrustedHostMiddleware
    from starlette.requests import Request
    from starlette.responses import JSONResponse, PlainTextResponse
    from starlette.routing import Mount, Route
    from starlette.staticfiles import StaticFiles

    lesson_cond = asyncio.Condition()
    lesson_version = 0
    latest_payload: dict[str, Any] | None = None
    active_sse = 0
    no_clients_event = asyncio.Event()
    no_clients_event.set()
    last_activity = time.monotonic()
    repo_root_str = str(repo_root)
    app_ref: dict[str, Starlette] = {}

    def touch_activity() -> None:
        nonlocal last_activity
        last_activity = time.monotonic()

    def build_payload(lesson: dict[str, Any], active_id: str, history: list[dict[str, str]]) -> dict[str, Any]:
        return {
            "lesson": lesson,
            "activeHistoryId": active_id,
            "history": history,
            "repoName": repo_root.name,
            "repoRoot": repo_root_str,
        }

    def run_git_diff(spec: str, rel_path: str) -> str:
        rel_posix = ""
        if rel_path:
            target, resolved_rel = resolve_repo_path(repo_root, rel_path)
            if target is None or resolved_rel is None:
                raise HTTPException(HTTPStatus.FORBIDDEN, "forbidden")
            rel_posix = resolved_rel

        cmd = ["git", "-C", repo_root_str, "diff", "--no-ext-diff", "--no-color"]
        effective_spec = spec or "working"
        if effective_spec == "working":
            try:
                base = (
                    "HEAD"
                    if mc.git_out(["rev-parse", "--verify", "HEAD"], repo_root, timeout=5)
                    else mc.git_out(["hash-object", "-t", "tree", "/dev/null"], repo_root, timeout=5)
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise HTTPException(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc)) from exc
            if base:
                cmd.append(base)
        elif effective_spec in ("staged", "cached"):
            cmd.append("--cached")
        else:
            cmd.extend(["--end-of-options", effective_spec])

        if rel_posix and rel_posix != ".":
            cmd.extend(["--", rel_posix])

        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=10, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            raise HTTPException(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc)) from exc
        if proc.returncode != 0:
            msg = proc.stderr.decode("utf-8", errors="replace").strip() or "git diff failed"
            raise HTTPException(HTTPStatus.BAD_REQUEST, msg)
        if len(proc.stdout) > MAX_FILE_BYTES:
            raise HTTPException(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Diff too large to display (filter by file path)")
        return proc.stdout.decode("utf-8", errors="replace")

    class ActivityAndNoStoreMiddleware:
        def __init__(self, asgi_app):
            self.asgi_app = asgi_app

        async def __call__(self, scope, receive, send):
            if scope["type"] != "http":
                await self.asgi_app(scope, receive, send)
                return
            touch_activity()
            add_no_store = not scope.get("path", "").startswith("/vendor/")

            async def send_wrapper(message):
                if add_no_store and message["type"] == "http.response.start":
                    MutableHeaders(raw=message.setdefault("headers", []))["Cache-Control"] = "no-store"
                await send(message)

            await self.asgi_app(scope, receive, send_wrapper)

    async def watch_idle() -> None:
        while True:
            await no_clients_event.wait()
            remaining = idle_timeout - (time.monotonic() - last_activity)
            if remaining <= 0:
                if active_sse == 0:
                    on_idle = getattr(app_ref["app"].state, "on_idle", None)
                    if on_idle is not None:
                        on_idle()
                return
            try:
                await asyncio.sleep(remaining)
            except asyncio.CancelledError:
                return

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        idle_task = asyncio.create_task(watch_idle()) if idle_timeout > 0 else None
        try:
            yield
        finally:
            if idle_task is not None:
                idle_task.cancel()
                try:
                    await idle_task
                except asyncio.CancelledError:
                    pass

    async def get_lesson(request: Request) -> JSONResponse:
        entry_id = request.query_params.get("id", "")
        repo_key = await asyncio.to_thread(lesson_repo_key, repo_root)
        try:
            lesson, active_id, history = await asyncio.to_thread(read_lesson_history, repo_key, entry_id)
        except (OSError, sqlite3.Error) as exc:
            raise HTTPException(HTTPStatus.INTERNAL_SERVER_ERROR, f"Unable to read history: {exc}") from exc
        if entry_id and lesson is None:
            raise HTTPException(HTTPStatus.NOT_FOUND, "Lesson not found")
        return JSONResponse(build_payload(lesson or {}, active_id, history))

    async def post_lesson(request: Request) -> JSONResponse:
        nonlocal lesson_version, latest_payload
        origin = request.headers.get("origin", "")
        if origin and not origin.startswith(LOCAL_ORIGINS):
            raise HTTPException(HTTPStatus.FORBIDDEN, "Cross-origin requests are forbidden")

        try:
            lesson = await request.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise HTTPException(HTTPStatus.BAD_REQUEST, "Invalid JSON body") from exc
        if not isinstance(lesson, dict):
            raise HTTPException(HTTPStatus.BAD_REQUEST, "Lesson JSON root must be an object")

        repo_key = await asyncio.to_thread(lesson_repo_key, repo_root)
        try:
            history, active_id = await asyncio.to_thread(record_history, repo_key, lesson)
        except (OSError, sqlite3.Error) as exc:
            raise HTTPException(HTTPStatus.INTERNAL_SERVER_ERROR, f"Unable to save history: {exc}") from exc

        payload = build_payload(lesson, active_id, history)
        async with lesson_cond:
            latest_payload = payload
            lesson_version += 1
            lesson_cond.notify_all()
        return JSONResponse(payload)

    async def get_file(request: Request) -> PlainTextResponse:
        rel = request.query_params.get("path", "")
        if not rel:
            raise HTTPException(HTTPStatus.FORBIDDEN, "forbidden")
        target, rel_posix = resolve_repo_path(repo_root, rel)
        if target is None or rel_posix is None:
            raise HTTPException(HTTPStatus.FORBIDDEN, "forbidden")
        if not target.exists():
            raise HTTPException(HTTPStatus.NOT_FOUND, "File not found")
        if not target.is_file():
            raise HTTPException(HTTPStatus.FORBIDDEN, "forbidden")
        try:
            if target.stat().st_size > MAX_FILE_BYTES:
                raise HTTPException(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "File too large to display")
            raw = await asyncio.to_thread(target.read_bytes)
        except OSError as exc:
            raise HTTPException(HTTPStatus.FORBIDDEN, "Unable to read file") from exc
        if b"\x00" in raw[:8192]:
            raise HTTPException(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Binary file cannot be displayed")
        text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        return PlainTextResponse(text)

    async def get_diff(request: Request) -> PlainTextResponse:
        spec = request.query_params.get("spec", "")
        rel = request.query_params.get("path", "")
        diff_text = await asyncio.to_thread(run_git_diff, spec, rel)
        return PlainTextResponse(diff_text)

    async def get_events(request: Request) -> EventSourceResponse:
        async def event_generator():
            nonlocal active_sse
            active_sse += 1
            no_clients_event.clear()
            seen = lesson_version
            try:
                yield ServerSentEvent(comment="connected")
                while True:
                    async with lesson_cond:
                        await lesson_cond.wait_for(lambda: lesson_version != seen)
                        seen = lesson_version
                        payload = latest_payload
                    if await request.is_disconnected():
                        return
                    yield JSONServerSentEvent(data=payload, event="lesson")
            finally:
                active_sse -= 1
                touch_activity()
                if active_sse == 0:
                    no_clients_event.set()

        return EventSourceResponse(event_generator(), ping=15, sep="\n")

    routes = [
        Route("/api/lesson", get_lesson, methods=["GET"]),
        Route("/api/lesson", post_lesson, methods=["POST"]),
        Route("/api/file", get_file),
        Route("/api/diff", get_diff),
        Route("/events", get_events),
        Mount("/", app=StaticFiles(directory=ASSETS_DIR, html=True)),
    ]
    middleware = [
        Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"]),
        Middleware(ActivityAndNoStoreMiddleware),
    ]
    app = Starlette(
        routes=routes,
        middleware=middleware,
        exception_handlers={
            HTTPException: lambda _req, exc: JSONResponse({"error": exc.detail}, status_code=exc.status_code),
        },
        lifespan=lifespan,
    )
    app_ref["app"] = app
    return app


def cmd_push(repo_root: Path, lesson_file: str | None) -> int:
    if lesson_file and lesson_file != "-":
        try:
            raw_text = Path(lesson_file).read_text(encoding="utf-8")
        except OSError as exc:
            print(f"Error: cannot read lesson file {lesson_file}: {exc}", file=sys.stderr)
            return 1
    else:
        raw_text = sys.stdin.read()

    try:
        lesson = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        print(f"Error: invalid lesson JSON: {exc}", file=sys.stderr)
        return 1
    if not isinstance(lesson, dict):
        print("Error: lesson JSON root must be an object.", file=sys.stderr)
        return 1

    server_file = server_state_path(repo_root)
    existing = read_server_state(server_file)
    if existing is not None:
        if existing["repo"] != str(repo_root):
            server_file.unlink(missing_ok=True)
        else:
            req = urllib.request.Request(
                f"http://127.0.0.1:{existing['port']}/api/lesson",
                data=json.dumps(lesson).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    resp_data = json.loads(resp.read().decode("utf-8"))
                if resp_data.get("repoRoot") == str(repo_root):
                    emit_json({
                        "status": "pushed",
                        "running": True,
                        "port": existing["port"],
                        "url": existing["url"],
                    })
                    return 0
                server_file.unlink(missing_ok=True)
            except urllib.error.HTTPError as exc:
                if exc.code not in (HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND, HTTPStatus.METHOD_NOT_ALLOWED):
                    detail = exc.read().decode("utf-8", errors="replace").strip()
                    print(f"Error: server rejected lesson ({exc.code}): {detail}", file=sys.stderr)
                    return 1
                server_file.unlink(missing_ok=True)
            except (urllib.error.URLError, OSError, ValueError, TimeoutError):
                server_file.unlink(missing_ok=True)

    try:
        record_history(lesson_repo_key(repo_root), lesson)
    except (OSError, sqlite3.Error) as exc:
        print(f"Error: cannot save lesson history: {exc}", file=sys.stderr)
        return 1
    emit_json({"status": "saved", "running": False})
    return 0


def cmd_serve(repo_root: Path, port: int, open_browser: bool, idle_timeout: float) -> int:
    ensure_venv_python()
    missing_assets = check_vendor_assets()
    if missing_assets:
        print(
            f"Error: missing vendor asset(s): {', '.join(missing_assets)}. "
            f"Run: python3 {REPO_ROOT_DIR / 'install.py'} --setup-only",
            file=sys.stderr,
        )
        return 1

    try:
        import uvicorn
    except ImportError as exc:
        print(f"Error: missing dependency ({exc.name}). Run: python3 {REPO_ROOT_DIR / 'install.py'} --setup-only", file=sys.stderr)
        return 1

    server_file = server_state_path(repo_root)
    if port == 0:
        existing = find_running_server(server_file, repo_root)
        if existing is not None:
            if open_browser:
                webbrowser.open(existing["url"])
            emit_json({"port": existing["port"], "url": existing["url"], "reused": True})
            return 0

    app = create_app(repo_root, idle_timeout=idle_timeout)
    bound_holder: list[int] = []

    def on_started(bound_port: int) -> None:
        bound_holder.append(bound_port)
        url = f"http://127.0.0.1:{bound_port}/"
        mc.write_json_atomic(server_file, {"port": bound_port, "url": url, "repo": str(repo_root)})
        emit_json({"port": bound_port, "url": url})
        if open_browser:
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()

    class LessonServer(uvicorn.Server):
        async def startup(self, sockets=None) -> None:
            await super().startup(sockets=sockets)
            on_started(self.servers[0].sockets[0].getsockname()[1])

    server = LessonServer(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False))
    app.state.on_idle = lambda: setattr(server, "should_exit", True)
    try:
        server.run()
    finally:
        if bound_holder:
            cleanup_server_state(server_file, bound_holder[0])
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="lesson-workspace.py",
        description="Push lessons to and serve a read-only local Lesson Workspace over 127.0.0.1.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    push_parser = sub.add_parser("push", help="Validate and cache a lesson JSON (from file or stdin), pushing live if a server is running")
    push_parser.add_argument("--repo", default=".", metavar="PATH", help="Target repository root (default: current directory)")
    push_parser.add_argument("lesson_file", nargs="?", default=None, help="Lesson JSON path (omit or '-' to read stdin)")

    serve_parser = sub.add_parser("serve", help="Serve the Lesson Workspace for a repository over 127.0.0.1")
    serve_parser.add_argument("--repo", default=".", metavar="PATH", help="Target repository root (default: current directory)")
    serve_parser.add_argument("--port", type=int, default=0, help="Localhost port (default: 0 for ephemeral)")
    serve_parser.add_argument("--open", action="store_true", help="Open the workspace URL in the default browser")
    serve_parser.add_argument(
        "--idle-timeout",
        type=float,
        default=DEFAULT_IDLE_TIMEOUT_SECONDS,
        help="Shut down after this many idle seconds with no open clients (0 disables; default: 1200)",
    )

    args = parser.parse_args(argv)
    repo_root = Path(args.repo).resolve()
    if not repo_root.is_dir():
        print(f"Error: repository path is not a directory: {repo_root}", file=sys.stderr)
        return 1

    if args.command == "push":
        return cmd_push(repo_root, args.lesson_file)
    return cmd_serve(repo_root, args.port, args.open, args.idle_timeout)


if __name__ == "__main__":
    sys.exit(main())
