#!/usr/bin/env python3
"""Read-only local Lesson Workspace server.

Serves an interactive lesson canvas alongside Pygments-highlighted repository
files, raw Git diffs for diff2html, and live watchfiles-backed SSE updates.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from http import HTTPStatus
from pathlib import Path
from typing import Any

REPO_ROOT_DIR = Path(__file__).resolve().parents[3]
VENV_DIR = REPO_ROOT_DIR / ".venv"
VENV_PYTHON = VENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
if VENV_PYTHON.is_file() and Path(sys.prefix).resolve() != VENV_DIR.resolve():
    if os.name == "nt":
        sys.exit(subprocess.call([str(VENV_PYTHON), str(Path(__file__).resolve()), *sys.argv[1:]]))
    os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), str(Path(__file__).resolve()), *sys.argv[1:]])

try:
    import uvicorn
    import watchfiles
    from pygments import highlight
    from pygments.formatters import HtmlFormatter
    from pygments.lexers import TextLexer, get_lexer_for_filename
    from pygments.util import ClassNotFound
    from sse_starlette import EventSourceResponse, ServerSentEvent
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import FileResponse, JSONResponse, Response
    from starlette.routing import Mount, Route
    from starlette.staticfiles import StaticFiles
except ImportError as exc:
    print(f"Error: missing dependency ({exc.name}). Run: python3 {REPO_ROOT_DIR / 'install.py'}", file=sys.stderr)
    sys.exit(1)

SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv"}
MAX_FILE_BYTES = 512 * 1024
MAX_HISTORY_ENTRIES = 15
DEFAULT_IDLE_TIMEOUT_SECONDS = 1200.0
ASSETS_DIR = Path(__file__).resolve().with_name("workspace")
NO_STORE = {"Cache-Control": "no-store"}


def highlight_file(rel_path: str, text: str) -> list[str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized:
        return []
    try:
        lexer = get_lexer_for_filename(rel_path, stripnl=False, ensurenl=False)
    except ClassNotFound:
        lexer = TextLexer(stripnl=False, ensurenl=False)
    rendered = highlight(normalized, lexer, HtmlFormatter(nowrap=True))
    lines = rendered.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def build_pygments_css() -> str:
    dark = HtmlFormatter(style="github-dark", nobackground=True).get_style_defs(".src")
    light = HtmlFormatter(style="default", nobackground=True).get_style_defs(".src")
    return f"{dark}\n@media (prefers-color-scheme: light) {{\n{light}\n}}\n"


def list_repo_files(repo_root: Path) -> list[str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            capture_output=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            paths = [p.decode("utf-8", errors="replace") for p in proc.stdout.split(b"\0") if p]
            return sorted(p for p in paths if (repo_root / p).is_file())
    except (OSError, subprocess.SubprocessError):
        pass

    files: list[str] = []
    for root, dirs, filenames in os.walk(repo_root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(filenames):
            files.append((Path(root) / name).relative_to(repo_root).as_posix())
    return files


def read_lesson_json(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not path.is_file():
        return None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, str(exc)
    if not isinstance(data, dict):
        return None, "Lesson JSON root must be an object"
    return data, None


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


def run_git_diff(repo_root: Path, spec: str, rel_path: str) -> tuple[str | None, str | None, str, int]:
    rel_posix = ""
    if rel_path:
        target, resolved_rel = resolve_repo_path(repo_root, rel_path)
        if target is None or resolved_rel is None:
            return None, "forbidden", "", HTTPStatus.FORBIDDEN
        rel_posix = resolved_rel

    cmd = ["git", "-C", str(repo_root), "diff", "--no-ext-diff", "--no-color"]
    effective_spec = spec or "working"
    if effective_spec == "working":
        try:
            head = subprocess.run(
                ["git", "-C", str(repo_root), "rev-parse", "--verify", "HEAD"],
                capture_output=True,
                timeout=5,
                check=False,
            )
            if head.returncode == 0:
                cmd.append("HEAD")
        except (OSError, subprocess.SubprocessError) as exc:
            return None, str(exc), rel_posix, HTTPStatus.INTERNAL_SERVER_ERROR
    elif effective_spec in ("staged", "cached"):
        cmd.append("--cached")
    else:
        cmd.extend(["--end-of-options", effective_spec])

    if rel_posix and rel_posix != ".":
        cmd.extend(["--", rel_posix])

    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, str(exc), rel_posix, HTTPStatus.INTERNAL_SERVER_ERROR
    if proc.returncode != 0:
        msg = proc.stderr.decode("utf-8", errors="replace").strip() or "git diff failed"
        return None, msg, rel_posix, HTTPStatus.BAD_REQUEST
    if len(proc.stdout) > MAX_FILE_BYTES:
        return None, "Diff too large to display", rel_posix, HTTPStatus.REQUEST_ENTITY_TOO_LARGE
    return proc.stdout.decode("utf-8", errors="replace"), None, rel_posix, HTTPStatus.OK


def user_css_path() -> Path:
    mentor_home = Path(os.environ.get("MENTOR_HOME") or Path.home() / ".mentor").expanduser()
    return mentor_home / "lesson.css"


def history_file_path(repo_root: Path) -> Path:
    override = os.environ.get("MENTOR_CACHE_DIR")
    if override:
        cache_root = Path(override).expanduser()
    elif os.name == "nt":
        cache_root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "mentor"
    else:
        cache_root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "mentor"
    safe_name = "".join(c if c.isalnum() or c in "._-" else "-" for c in repo_root.name.lower()).strip("-.") or "repo"
    digest = hashlib.sha256(str(repo_root.resolve()).encode("utf-8")).hexdigest()[:12]
    return cache_root / "lessons" / f"{safe_name}--{digest}.json"


def read_history(path: Path) -> list[dict[str, Any]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [
                e for e in raw
                if isinstance(e, dict)
                and isinstance(e.get("id"), str)
                and isinstance(e.get("title"), str)
                and isinstance(e.get("lesson"), dict)
            ]
    except (OSError, json.JSONDecodeError):
        pass
    return []


def record_history(path: Path, lesson: dict[str, Any] | None) -> tuple[list[dict[str, Any]], str]:
    entries = read_history(path)
    if not lesson or (not lesson.get("title") and not lesson.get("steps")):
        return entries, ""
    title = str(lesson.get("title") or "Lesson").strip() or "Lesson"
    norm = title.lower()
    saved_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    existing = next((e for e in entries if e["title"].strip().lower() == norm), None)
    entry_id = existing["id"] if existing else str(time.time_ns())
    updated = [e for e in entries if e["id"] != entry_id]
    updated.insert(0, {"id": entry_id, "title": title, "savedAt": saved_at, "lesson": lesson})
    updated = updated[:MAX_HISTORY_ENTRIES]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(updated, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass
    return updated, entry_id


def history_meta(entries: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [
        {"id": e["id"], "title": e["title"], "savedAt": str(e.get("savedAt") or "")}
        for e in entries
    ]


def create_app(
    repo_root: Path,
    lesson_file: Path | None,
    idle_timeout: float = DEFAULT_IDLE_TIMEOUT_SECONDS,
    on_idle: Callable[[], None] | None = None,
) -> Starlette:
    resolved_lesson_file = lesson_file.resolve() if lesson_file is not None else None
    history_path = history_file_path(repo_root)
    if resolved_lesson_file is not None:
        initial_lesson, _ = read_lesson_json(resolved_lesson_file)
        if initial_lesson is not None:
            record_history(history_path, initial_lesson)
    pygments_css = build_pygments_css()
    shutdown_event = asyncio.Event()
    active_sse = 0
    last_activity = time.monotonic()

    def touch_activity() -> None:
        nonlocal last_activity
        last_activity = time.monotonic()

    async def watch_idle() -> None:
        interval = min(15.0, max(0.05, idle_timeout / 4.0))
        while not shutdown_event.is_set():
            await asyncio.sleep(interval)
            if active_sse == 0 and (time.monotonic() - last_activity) >= idle_timeout:
                if on_idle is not None:
                    on_idle()
                return

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        idle_task = asyncio.create_task(watch_idle()) if (idle_timeout > 0 and on_idle is not None) else None
        try:
            yield
        finally:
            shutdown_event.set()
            if idle_task is not None:
                idle_task.cancel()
                try:
                    await idle_task
                except asyncio.CancelledError:
                    pass

    def static_file_route(filename: str):
        async def endpoint(_request: Request) -> FileResponse:
            touch_activity()
            return FileResponse(ASSETS_DIR / filename, headers=NO_STORE)
        return endpoint

    async def get_pygments_css(_request: Request) -> Response:
        return Response(pygments_css, media_type="text/css; charset=utf-8")

    async def get_user_css(_request: Request) -> Response:
        css_file = user_css_path()
        try:
            body = css_file.read_bytes() if css_file.is_file() else b""
        except OSError:
            body = b""
        return Response(body, media_type="text/css; charset=utf-8", headers=NO_STORE)

    async def get_history(_request: Request) -> JSONResponse:
        touch_activity()
        entries = await asyncio.to_thread(read_history, history_path)
        return JSONResponse(
            {"history": history_meta(entries), "activeHistoryId": entries[0]["id"] if entries else ""},
            headers=NO_STORE,
        )

    async def get_lesson(request: Request) -> JSONResponse:
        touch_activity()
        all_files = await asyncio.to_thread(list_repo_files, repo_root)
        entry_id = request.query_params.get("id", "")
        if entry_id:
            entries = await asyncio.to_thread(read_history, history_path)
            entry = next((e for e in entries if e["id"] == entry_id), None)
            if entry is None:
                return JSONResponse({"error": "Lesson not found"}, status_code=HTTPStatus.NOT_FOUND)
            return JSONResponse(
                {
                    "lesson": entry["lesson"],
                    "activeHistoryId": entry["id"],
                    "history": history_meta(entries),
                    "allFiles": all_files,
                    "repoName": repo_root.name,
                },
                headers=NO_STORE,
            )

        if resolved_lesson_file is None:
            entries = await asyncio.to_thread(read_history, history_path)
            latest = entries[0] if entries else None
            return JSONResponse(
                {
                    "lesson": latest["lesson"] if latest else {},
                    "activeHistoryId": latest["id"] if latest else "",
                    "history": history_meta(entries),
                    "allFiles": all_files,
                    "repoName": repo_root.name,
                },
                headers=NO_STORE,
            )

        lesson, err = read_lesson_json(resolved_lesson_file)
        if lesson is not None:
            entries, active_id = await asyncio.to_thread(record_history, history_path, lesson)
        else:
            entries = await asyncio.to_thread(read_history, history_path)
            active_id = ""
        payload: dict[str, Any] = {
            "lesson": lesson or {},
            "activeHistoryId": active_id,
            "history": history_meta(entries),
            "allFiles": all_files,
            "repoName": repo_root.name,
        }
        if err:
            payload["error"] = f"Invalid lesson JSON: {err}"
        return JSONResponse(payload, headers=NO_STORE)

    async def get_file(request: Request) -> JSONResponse:
        touch_activity()
        rel = request.query_params.get("path", "")
        if not rel:
            return JSONResponse({"error": "forbidden"}, status_code=HTTPStatus.FORBIDDEN)
        target, rel_posix = resolve_repo_path(repo_root, rel)
        if target is None or rel_posix is None:
            return JSONResponse({"error": "forbidden"}, status_code=HTTPStatus.FORBIDDEN)
        if not target.exists():
            return JSONResponse({"error": "File not found"}, status_code=HTTPStatus.NOT_FOUND)
        if not target.is_file():
            return JSONResponse({"error": "forbidden"}, status_code=HTTPStatus.FORBIDDEN)
        try:
            if target.stat().st_size > MAX_FILE_BYTES:
                return JSONResponse({"error": "File too large to display"}, status_code=HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            raw = await asyncio.to_thread(target.read_bytes)
        except OSError:
            return JSONResponse({"error": "Unable to read file"}, status_code=HTTPStatus.FORBIDDEN)
        if b"\x00" in raw[:8192]:
            return JSONResponse({"error": "Binary file cannot be displayed"}, status_code=HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
        text = raw.decode("utf-8", errors="replace")
        html_lines = await asyncio.to_thread(highlight_file, rel_posix, text)
        return JSONResponse({"path": rel_posix, "htmlLines": html_lines}, headers=NO_STORE)

    async def get_diff(request: Request) -> JSONResponse:
        touch_activity()
        spec = request.query_params.get("spec", "")
        rel = request.query_params.get("path", "")
        diff_text, err, rel_posix, status = await asyncio.to_thread(run_git_diff, repo_root, spec, rel)
        if err is not None:
            return JSONResponse({"error": err}, status_code=status)
        return JSONResponse({"path": rel_posix, "diff": spec or "working", "raw": diff_text or ""}, headers=NO_STORE)

    async def get_events(request: Request) -> EventSourceResponse:
        async def event_generator():
            nonlocal active_sse
            active_sse += 1
            touch_activity()
            try:
                yield ServerSentEvent(comment="connected")
                if resolved_lesson_file is None:
                    while not shutdown_event.is_set() and not await request.is_disconnected():
                        await asyncio.sleep(1.0)
                    return
                watch_dir = resolved_lesson_file.parent
                while not watch_dir.is_dir():
                    if shutdown_event.is_set() or await request.is_disconnected():
                        return
                    await asyncio.sleep(0.5)
                async for changes in watchfiles.awatch(
                    watch_dir,
                    recursive=False,
                    watch_filter=None,
                    debounce=150,
                    step=50,
                    stop_event=shutdown_event,
                ):
                    if await request.is_disconnected():
                        return
                    if not any(Path(changed).resolve() == resolved_lesson_file for _, changed in changes):
                        continue
                    lesson, _ = read_lesson_json(resolved_lesson_file)
                    if lesson is not None:
                        await asyncio.to_thread(record_history, history_path, lesson)
                        yield ServerSentEvent(data=json.dumps(lesson, separators=(",", ":")), event="lesson")
            finally:
                active_sse -= 1
                touch_activity()

        return EventSourceResponse(event_generator(), ping=15, sep="\n", headers=NO_STORE)

    routes = [
        Route("/", static_file_route("index.html")),
        Route("/style.css", static_file_route("style.css")),
        Route("/app.js", static_file_route("app.js")),
        Route("/pygments.css", get_pygments_css),
        Route("/user.css", get_user_css),
        Route("/api/lesson", get_lesson),
        Route("/api/history", get_history),
        Route("/api/file", get_file),
        Route("/api/diff", get_diff),
        Route("/events", get_events),
        Mount("/vendor", app=StaticFiles(directory=ASSETS_DIR / "vendor", check_dir=False)),
    ]
    return Starlette(routes=routes, lifespan=lifespan)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="lesson-workspace.py",
        description="Serve a read-only local Lesson Workspace over 127.0.0.1.",
    )
    parser.add_argument("--repo", default=".", metavar="PATH", help="Target repository root (default: current directory)")
    parser.add_argument("--lesson-file", default=None, metavar="PATH", help="Lesson JSON file path (omit to open the latest cached lesson)")
    parser.add_argument("--port", type=int, default=0, help="Localhost port (default: 0 for ephemeral)")
    parser.add_argument("--open", action="store_true", help="Open the workspace URL in the default browser")
    parser.add_argument(
        "--idle-timeout",
        type=float,
        default=DEFAULT_IDLE_TIMEOUT_SECONDS,
        help="Shut down after this many idle seconds with no open clients (0 disables; default: 1200)",
    )
    args = parser.parse_args(argv)

    repo_root = Path(args.repo).resolve()
    if not repo_root.is_dir():
        print(f"Error: repository path is not a directory: {repo_root}", file=sys.stderr)
        sys.exit(1)

    server_holder: list[uvicorn.Server] = []

    def trigger_idle_shutdown() -> None:
        if server_holder:
            server_holder[0].should_exit = True

    lesson_path = Path(args.lesson_file) if args.lesson_file else None
    app = create_app(repo_root, lesson_path, idle_timeout=args.idle_timeout, on_idle=trigger_idle_shutdown)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", args.port))
    sock.listen(128)
    port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/"

    print(f"LESSON_WORKSPACE_PORT={port}", flush=True)
    print(f"LESSON_WORKSPACE_URL={url}", flush=True)
    timer: threading.Timer | None = None
    if args.open:
        timer = threading.Timer(0.2, webbrowser.open, args=[url])
        timer.daemon = True
        timer.start()
    try:
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        server_holder.append(server)
        server.run(sockets=[sock])
    finally:
        if timer is not None:
            timer.cancel()
        sock.close()


if __name__ == "__main__":
    main()
