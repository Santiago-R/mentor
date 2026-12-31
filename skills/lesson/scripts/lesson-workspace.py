#!/usr/bin/env python3
"""Read-only local Lesson Workspace backed by localpane and repopin."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT_DIR = Path(__file__).resolve().parents[3]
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


def ensure_venv_python() -> None:
    if VENV_PYTHON.is_file() and Path(sys.prefix).resolve() != VENV_DIR.resolve():
        script = str(Path(__file__).resolve())
        if os.name == "nt":
            sys.exit(subprocess.call([str(VENV_PYTHON), script, *sys.argv[1:]]))
        os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), script, *sys.argv[1:]])


def lesson_repo_key(repo_root: Path) -> str:
    from repopin import identify

    ident = identify(repo_root, allow_non_git=True)
    assert ident is not None
    return ident.stable_id


def _lesson_title(lesson: dict[str, Any]) -> str:
    return str(lesson.get("title") or "Lesson").strip() or "Lesson"


def _lesson_dedup_key(lesson: dict[str, Any]) -> str:
    return _lesson_title(lesson).lower()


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


def create_pane(repo_root: Path, idle_timeout: float = DEFAULT_IDLE_TIMEOUT_SECONDS):
    from http import HTTPStatus

    from localpane import LocalPane
    from repopin import git_out
    from starlette.exceptions import HTTPException
    from starlette.requests import Request
    from starlette.responses import PlainTextResponse

    resolved_root = repo_root.resolve()
    pane = LocalPane(
        "mentor",
        key=str(resolved_root),
        store_key=lambda: lesson_repo_key(resolved_root),
        static_dir=ASSETS_DIR,
        state_path="/api/lesson",
        event_name="lesson",
        payload_key="lesson",
        cached_prefixes=("/vendor/",),
        extra_meta={"repoName": resolved_root.name, "repoRoot": str(resolved_root)},
        dedup_key=_lesson_dedup_key,
        item_title=_lesson_title,
        history_limit=MAX_HISTORY_ENTRIES,
        idle_timeout=idle_timeout,
        cache_env_var="MENTOR_CACHE_DIR",
        db_name="lessons.db",
    )

    @pane.get("/api/file")
    def get_file(request: Request) -> PlainTextResponse:
        rel = request.query_params.get("path", "")
        if not rel:
            raise HTTPException(HTTPStatus.FORBIDDEN, "forbidden")
        target, _rel_posix = resolve_repo_path(resolved_root, rel)
        if target is None:
            raise HTTPException(HTTPStatus.FORBIDDEN, "forbidden")
        if not target.exists():
            raise HTTPException(HTTPStatus.NOT_FOUND, "File not found")
        if not target.is_file():
            raise HTTPException(HTTPStatus.FORBIDDEN, "forbidden")
        try:
            if target.stat().st_size > MAX_FILE_BYTES:
                raise HTTPException(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "File too large to display")
            raw = target.read_bytes()
        except OSError as exc:
            raise HTTPException(HTTPStatus.FORBIDDEN, "Unable to read file") from exc
        if b"\x00" in raw[:8192]:
            raise HTTPException(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Binary file cannot be displayed")
        return PlainTextResponse(raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n"))

    @pane.get("/api/diff")
    def get_diff(request: Request) -> PlainTextResponse:
        spec = request.query_params.get("spec", "")
        rel = request.query_params.get("path", "")
        rel_posix = ""
        if rel:
            target, resolved_rel = resolve_repo_path(resolved_root, rel)
            if target is None or resolved_rel is None:
                raise HTTPException(HTTPStatus.FORBIDDEN, "forbidden")
            rel_posix = resolved_rel

        cmd = ["git", "-C", str(resolved_root), "diff", "--no-ext-diff", "--no-color"]
        effective_spec = spec or "working"
        if effective_spec == "working":
            try:
                base = (
                    "HEAD"
                    if git_out(["rev-parse", "--verify", "HEAD"], resolved_root, timeout=5)
                    else git_out(["hash-object", "-t", "tree", "/dev/null"], resolved_root, timeout=5)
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
        return PlainTextResponse(proc.stdout.decode("utf-8", errors="replace"))

    return pane


def cmd_push(repo_root: Path, lesson_file: str | None) -> int:
    from localpane import PushError, push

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

    try:
        res = push(
            "mentor",
            lesson,
            key=str(repo_root),
            store_key=lesson_repo_key(repo_root),
            state_path="/api/lesson",
            dedup_key=_lesson_dedup_key,
            item_title=_lesson_title,
            history_limit=MAX_HISTORY_ENTRIES,
            cache_env_var="MENTOR_CACHE_DIR",
            db_name="lessons.db",
        )
    except (PushError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(res.to_dict()), flush=True)
    return 0


def cmd_serve(repo_root: Path, port: int, open_browser: bool, idle_timeout: float) -> int:
    missing_assets = check_vendor_assets()
    if missing_assets:
        print(
            f"Error: missing vendor asset(s): {', '.join(missing_assets)}. "
            f"Run: python3 {REPO_ROOT_DIR / 'install.py'} --setup-only",
            file=sys.stderr,
        )
        return 1
    create_pane(repo_root, idle_timeout=idle_timeout).run(port=port, open=open_browser)
    return 0


def main(argv: list[str] | None = None) -> int:
    ensure_venv_python()
    parser = argparse.ArgumentParser(
        prog="lesson-workspace.py",
        description="Push lessons to and serve a read-only local Lesson Workspace over 127.0.0.1.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    push_p = sub.add_parser("push", help="Validate and cache a lesson JSON (from file or stdin), pushing live if running")
    push_p.add_argument("--repo", default=".", metavar="PATH", help="Target repository root (default: current directory)")
    push_p.add_argument("lesson_file", nargs="?", default=None, help="Lesson JSON path (omit or '-' to read stdin)")

    serve_p = sub.add_parser("serve", help="Serve the Lesson Workspace for a repository over 127.0.0.1")
    serve_p.add_argument("--repo", default=".", metavar="PATH", help="Target repository root (default: current directory)")
    serve_p.add_argument("--port", type=int, default=0, help="Localhost port (default: 0 for ephemeral)")
    serve_p.add_argument("--open", action="store_true", help="Open the workspace URL in the default browser")
    serve_p.add_argument(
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
