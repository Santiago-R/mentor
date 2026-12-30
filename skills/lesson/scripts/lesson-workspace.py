#!/usr/bin/env python3
"""Read-only local Lesson Workspace server.

Serves an interactive lesson canvas alongside synced, syntax-highlighted
repository files over localhost (127.0.0.1) using Python 3 stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv"}
POLL_INTERVAL_SECONDS = 0.4
ASSETS_DIR = Path(__file__).resolve().with_name("workspace")
STATIC_ASSETS: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
}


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
            rel = (Path(root) / name).relative_to(repo_root).as_posix()
            files.append(rel)
    return files


def read_lesson_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def file_mtime_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


class WorkspaceServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def user_css_path() -> Path:
    mentor_home = Path(os.environ.get("MENTOR_HOME") or Path.home() / ".mentor")
    return mentor_home / "lesson.css"


def make_handler(repo_root: Path, lesson_file: Path) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def send_bytes(self, body: bytes, content_type: str, status: int = HTTPStatus.OK) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
            self.send_bytes(json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8", status)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path in STATIC_ASSETS:
                filename, content_type = STATIC_ASSETS[parsed.path]
                self.send_bytes((ASSETS_DIR / filename).read_bytes(), content_type)
                return

            if parsed.path == "/user.css":
                css_file = user_css_path()
                body = css_file.read_bytes() if css_file.is_file() else b""
                self.send_bytes(body, "text/css; charset=utf-8")
                return

            if parsed.path == "/api/lesson":
                lesson = read_lesson_json(lesson_file) or {}
                self.send_json({
                    "lesson": lesson,
                    "allFiles": list_repo_files(repo_root),
                    "repoName": repo_root.name,
                })
                return

            if parsed.path == "/api/file":
                rel = parse_qs(parsed.query).get("path", [""])[0]
                if not rel:
                    self.send_json({"error": "forbidden"}, status=HTTPStatus.FORBIDDEN)
                    return
                try:
                    target = (repo_root / rel).resolve()
                except OSError:
                    self.send_json({"error": "forbidden"}, status=HTTPStatus.FORBIDDEN)
                    return
                if not target.is_relative_to(repo_root) or not target.is_file():
                    self.send_json({"error": "forbidden"}, status=HTTPStatus.FORBIDDEN)
                    return
                rel_path = target.relative_to(repo_root)
                if ".git" in rel_path.parts:
                    self.send_json({"error": "forbidden"}, status=HTTPStatus.FORBIDDEN)
                    return
                text = target.read_text(encoding="utf-8", errors="replace")
                self.send_json({"path": rel_path.as_posix(), "lines": text.splitlines()})
                return

            if parsed.path == "/events":
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                last_mtime = file_mtime_ns(lesson_file)
                try:
                    self.wfile.write(b": connected\n\n")
                    self.wfile.flush()
                    while True:
                        time.sleep(POLL_INTERVAL_SECONDS)
                        mtime = file_mtime_ns(lesson_file)
                        if mtime and mtime != last_mtime:
                            last_mtime = mtime
                            lesson = read_lesson_json(lesson_file)
                            if lesson is not None:
                                payload = json.dumps(lesson, separators=(",", ":"))
                                msg = f"event: lesson\ndata: {payload}\n\n".encode("utf-8")
                                self.wfile.write(msg)
                                self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

            self.send_error(HTTPStatus.NOT_FOUND)

    return Handler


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

    for filename, _ in STATIC_ASSETS.values():
        asset_path = ASSETS_DIR / filename
        if not asset_path.is_file():
            print(f"Error: workspace asset not found: {asset_path}", file=sys.stderr)
            sys.exit(1)

    lesson_file = Path(args.lesson_file)
    server = WorkspaceServer(("127.0.0.1", args.port), make_handler(repo_root, lesson_file))
    port = server.server_address[1]

    print(f"LESSON_WORKSPACE_PORT={port}", flush=True)
    print(f"LESSON_WORKSPACE_URL=http://127.0.0.1:{port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
