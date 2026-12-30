#!/usr/bin/env python3
"""Read-only local Lesson Workspace server.

Serves an interactive lesson canvas alongside Pygments-highlighted repository
files, raw Git diffs for diff2html, and live watchfiles-backed SSE updates.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
from contextlib import asynccontextmanager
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


def create_app(repo_root: Path, lesson_file: Path) -> Starlette:
    lesson_file = lesson_file.resolve()
    pygments_css = build_pygments_css()
    shutdown_event = asyncio.Event()

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        try:
            yield
        finally:
            shutdown_event.set()

    def static_file_route(filename: str):
        async def endpoint(_request: Request) -> FileResponse:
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

    async def get_lesson(_request: Request) -> JSONResponse:
        lesson, err = read_lesson_json(lesson_file)
        payload: dict[str, Any] = {
            "lesson": lesson or {},
            "allFiles": await asyncio.to_thread(list_repo_files, repo_root),
            "repoName": repo_root.name,
        }
        if err:
            payload["error"] = f"Invalid lesson JSON: {err}"
        return JSONResponse(payload, headers=NO_STORE)

    async def get_file(request: Request) -> JSONResponse:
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
        spec = request.query_params.get("spec", "")
        rel = request.query_params.get("path", "")
        diff_text, err, rel_posix, status = await asyncio.to_thread(run_git_diff, repo_root, spec, rel)
        if err is not None:
            return JSONResponse({"error": err}, status_code=status)
        return JSONResponse({"path": rel_posix, "diff": spec or "working", "raw": diff_text or ""}, headers=NO_STORE)

    async def get_events(request: Request) -> EventSourceResponse:
        async def event_generator():
            yield ServerSentEvent(comment="connected")
            watch_dir = lesson_file.parent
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
                if not any(Path(changed).resolve() == lesson_file for _, changed in changes):
                    continue
                lesson, _ = read_lesson_json(lesson_file)
                if lesson is not None:
                    yield ServerSentEvent(data=json.dumps(lesson, separators=(",", ":")), event="lesson")

        return EventSourceResponse(event_generator(), ping=15, sep="\n", headers=NO_STORE)

    routes = [
        Route("/", static_file_route("index.html")),
        Route("/style.css", static_file_route("style.css")),
        Route("/app.js", static_file_route("app.js")),
        Route("/pygments.css", get_pygments_css),
        Route("/user.css", get_user_css),
        Route("/api/lesson", get_lesson),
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
    parser.add_argument("--repo", required=True, metavar="PATH", help="Target repository root")
    parser.add_argument("--lesson-file", required=True, metavar="PATH", help="Lesson JSON file path")
    parser.add_argument("--port", type=int, default=0, help="Localhost port (default: 0 for ephemeral)")
    args = parser.parse_args(argv)

    repo_root = Path(args.repo).resolve()
    if not repo_root.is_dir():
        print(f"Error: repository path is not a directory: {repo_root}", file=sys.stderr)
        sys.exit(1)

    app = create_app(repo_root, Path(args.lesson_file))
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", args.port))
    sock.listen(128)
    port = sock.getsockname()[1]

    print(f"LESSON_WORKSPACE_PORT={port}", flush=True)
    print(f"LESSON_WORKSPACE_URL=http://127.0.0.1:{port}/", flush=True)
    try:
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        server.run(sockets=[sock])
    finally:
        sock.close()


if __name__ == "__main__":
    main()
