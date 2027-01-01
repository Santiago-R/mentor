#!/usr/bin/env python3
"""Read-only local Lesson Workspace backed by localpane and repopin."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT_DIR = Path(__file__).resolve().parents[3]
VENV_DIR = REPO_ROOT_DIR / ".venv"
VENV_PYTHON = VENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
ASSETS_DIR = Path(__file__).resolve().with_name("workspace")
VENDOR_DIR = ASSETS_DIR / "vendor"
VENDOR_MANIFEST = ASSETS_DIR / "vendor-manifest.json"
MAX_FILE_BYTES = 512 * 1024
MAX_HISTORY_ENTRIES = 15
DEFAULT_IDLE_TIMEOUT_SECONDS = 1200.0
APP_NAME = "lesson"
CACHE_DIR_ENV = "LESSON_CACHE_DIR"
DEFAULT_PORT = 26644


def ensure_venv_python() -> None:
    if not VENV_PYTHON.is_file():
        print(
            f"Error: Python environment not found at {VENV_DIR}. "
            f"Run: python3 {REPO_ROOT_DIR / 'install.py'} --setup-only",
            file=sys.stderr,
        )
        sys.exit(1)
    if Path(sys.prefix).resolve() != VENV_DIR.resolve():
        script = str(Path(__file__).resolve())
        if os.name == "nt":
            sys.exit(subprocess.call([str(VENV_PYTHON), script, *sys.argv[1:]]))
        os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), script, *sys.argv[1:]])


if __name__ == "__main__":
    ensure_venv_python()

from localpane import push, start_detached  # noqa: E402
from repopin import identify  # noqa: E402


def _lesson_title(lesson: dict[str, Any]) -> str:
    return str(lesson.get("title") or "Lesson").strip() or "Lesson"


def _lesson_dedup_key(lesson: dict[str, Any]) -> str:
    return _lesson_title(lesson).lower()


def resolve_checkout(repo_root: Path) -> tuple[Path, str, str | None]:
    resolved_root = repo_root.resolve()
    ident = identify(resolved_root, allow_non_git=True)
    assert ident is not None
    checkout_root = (ident.toplevel or resolved_root).resolve()
    return checkout_root, ident.stable_id, (ident.path_key if ident.root_short else None)


def required_vendor_assets() -> list[str]:
    try:
        entries = json.loads(VENDOR_MANIFEST.read_text(encoding="utf-8"))
        if not isinstance(entries, list):
            raise TypeError("manifest root must be a JSON array")
        names: list[str] = []
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("file"), str) or not entry["file"]:
                raise ValueError("manifest entries must be objects with non-empty 'file' strings")
            names.append(entry["file"])
        return names
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError(f"cannot read vendor manifest {VENDOR_MANIFEST}: {exc}") from exc


def check_vendor_assets() -> list[str]:
    return [name for name in required_vendor_assets() if not (VENDOR_DIR / name).is_file()]


def _require_vendor_assets() -> None:
    missing_assets = check_vendor_assets()
    if missing_assets:
        raise RuntimeError(
            f"missing vendor asset(s): {', '.join(missing_assets)}. "
            f"Run: python3 {REPO_ROOT_DIR / 'install.py'} --setup-only"
        )


def resolve_repo_path(repo_root: Path, rel_path: str) -> tuple[Path | None, str | None]:
    if not rel_path or "\x00" in rel_path:
        return None, None
    try:
        resolved_root = repo_root.resolve()
        target = (resolved_root / rel_path).resolve()
    except (OSError, ValueError):
        return None, None
    if not target.is_relative_to(resolved_root):
        return None, None
    rel_obj = target.relative_to(resolved_root)
    if ".git" in rel_obj.parts:
        return None, None
    return target, rel_obj.as_posix()


def validate_lesson(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("lesson JSON root must be an object.")
    if "title" in data and not isinstance(data["title"], str):
        raise ValueError("'title' must be a string.")
    if "steps" in data:
        if not isinstance(data["steps"], list) or not all(isinstance(s, dict) for s in data["steps"]):
            raise ValueError("'steps' must be a list of objects.")
    if "focusedFiles" in data:
        focused = data["focusedFiles"]
        if not isinstance(focused, list) or not all(
            isinstance(f, dict) and isinstance(f.get("path"), str) and bool(f["path"]) for f in focused
        ):
            raise ValueError("'focusedFiles' must be a list of objects with non-empty 'path' strings.")
    return data


def build_pane(*, idle_timeout: float = DEFAULT_IDLE_TIMEOUT_SECONDS, cache_dir: str | None = None) -> Any:
    from http import HTTPStatus

    from localpane import LocalPane
    from starlette.exceptions import HTTPException
    from starlette.requests import Request
    from starlette.responses import PlainTextResponse

    effective_cache_dir = cache_dir if cache_dir is not None else (os.environ.get(CACHE_DIR_ENV) or None)
    pane = LocalPane(
        APP_NAME,
        static_dir=ASSETS_DIR,
        history_limit=MAX_HISTORY_ENTRIES,
        dedup_key=_lesson_dedup_key,
        item_title=_lesson_title,
        idle_timeout=idle_timeout,
        cache_dir=effective_cache_dir,
    )

    def _repo_root(request: Request) -> Path:
        raw = request.state.instance.meta.get("repo_root", "")
        root = Path(str(raw))
        if not raw or not root.is_dir():
            raise HTTPException(HTTPStatus.NOT_FOUND, "Unknown checkout")
        return root

    @pane.get("/api/file")
    def get_file(request: Request) -> PlainTextResponse:
        resolved_root = _repo_root(request)
        rel = request.query_params.get("path", "")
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
        resolved_root = _repo_root(request)
        spec = request.query_params.get("spec", "")
        rel = request.query_params.get("path", "")
        rel_posix = ""
        if rel:
            target, resolved_rel = resolve_repo_path(resolved_root, rel)
            if target is None or resolved_rel is None:
                raise HTTPException(HTTPStatus.FORBIDDEN, "forbidden")
            rel_posix = resolved_rel

        cmd = ["git", "-c", "core.quotepath=false", "-C", str(resolved_root), "diff", "--no-ext-diff", "--no-color"]
        effective_spec = spec or "working"
        if effective_spec == "working":
            try:
                head_res = subprocess.run(
                    ["git", "-C", str(resolved_root), "rev-parse", "--verify", "HEAD"],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
                if head_res.returncode == 0:
                    cmd.append("HEAD")
                else:
                    empty_res = subprocess.run(
                        ["git", "-C", str(resolved_root), "hash-object", "-t", "tree", "--stdin"],
                        input=b"",
                        capture_output=True,
                        timeout=5,
                        check=False,
                    )
                    if empty_res.returncode != 0:
                        msg = empty_res.stderr.decode("utf-8", errors="replace").strip() or "git hash-object failed"
                        raise HTTPException(HTTPStatus.INTERNAL_SERVER_ERROR, msg)
                    cmd.append(empty_res.stdout.decode("utf-8", errors="replace").strip())
            except (OSError, subprocess.SubprocessError) as exc:
                raise HTTPException(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc)) from exc
        elif effective_spec == "staged":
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


def _serve_argv(*, port: int, idle_timeout: float) -> list[str]:
    return [
        sys.executable,
        str(Path(__file__).resolve()),
        "serve",
        "--port",
        str(port),
        "--idle-timeout",
        str(idle_timeout),
    ]


def cmd_push(
    repo_root: Path,
    lesson_file: str | None,
    *,
    port: int = DEFAULT_PORT,
    idle_timeout: float = DEFAULT_IDLE_TIMEOUT_SECONDS,
) -> int:
    try:
        _require_vendor_assets()
        raw_text = Path(lesson_file).read_text(encoding="utf-8") if (lesson_file and lesson_file != "-") else sys.stdin.read()
        lesson = validate_lesson(json.loads(raw_text))
        cache_dir = os.environ.get(CACHE_DIR_ENV) or None
        checkout_root, store_key, migrate_from = resolve_checkout(repo_root)
        res = push(
            APP_NAME,
            lesson,
            key=str(checkout_root),
            store_key=store_key,
            meta={"repo_root": str(checkout_root)},
            migrate_from=migrate_from,
            dedup_key=_lesson_dedup_key,
            item_title=_lesson_title,
            history_limit=MAX_HISTORY_ENTRIES,
            port=port,
            cache_dir=cache_dir,
            start_argv=_serve_argv(port=port, idle_timeout=idle_timeout),
        )
        print(json.dumps(res.to_dict()), flush=True)
        return 0
    except (RuntimeError, ValueError, OSError, sqlite3.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


def cmd_serve(
    repo_root: Path | None,
    *,
    port: int = DEFAULT_PORT,
    open_browser: bool = False,
    daemon: bool = False,
    idle_timeout: float = DEFAULT_IDLE_TIMEOUT_SECONDS,
) -> int:
    try:
        _require_vendor_assets()
        cache_dir = os.environ.get(CACHE_DIR_ENV) or None
        if repo_root is None:
            build_pane(idle_timeout=idle_timeout, cache_dir=cache_dir).run(port=port, open=False, emit_json=True)
            return 0

        checkout_root, store_key, migrate_from = resolve_checkout(repo_root)
        if daemon:
            info = start_detached(
                APP_NAME,
                _serve_argv(port=port, idle_timeout=idle_timeout),
                key=str(checkout_root),
                store_key=store_key,
                meta={"repo_root": str(checkout_root)},
                migrate_from=migrate_from,
                history_limit=MAX_HISTORY_ENTRIES,
                port=port,
                cache_dir=cache_dir,
                open=open_browser,
            )
            print(json.dumps(info), flush=True)
            return 0

        build_pane(idle_timeout=idle_timeout, cache_dir=cache_dir).run(
            port=port,
            key=str(checkout_root),
            store_key=store_key,
            meta={"repo_root": str(checkout_root)},
            migrate_from=migrate_from,
            open=open_browser,
        )
        return 0
    except (RuntimeError, ValueError, OSError, sqlite3.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="lesson-workspace.py",
        description="Push lessons to and serve the shared local Lesson Workspace hub over 127.0.0.1.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    push_p = sub.add_parser("push", help="Validate and push lesson JSON, starting the hub detached if needed")
    push_p.add_argument("--repo", default=".", metavar="PATH", help="Target repository root (default: current directory)")
    push_p.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Hub port on 127.0.0.1 (default: {DEFAULT_PORT})")
    push_p.add_argument(
        "--idle-timeout",
        type=float,
        default=DEFAULT_IDLE_TIMEOUT_SECONDS,
        help="Idle auto-exit timeout in seconds when starting the hub (0 disables; default: 1200)",
    )
    push_p.add_argument("lesson_file", nargs="?", default=None, help="Lesson JSON path (omit or '-' to read stdin)")

    serve_p = sub.add_parser("serve", help="Serve the shared Lesson Workspace hub over 127.0.0.1")
    serve_p.add_argument("--repo", default=None, metavar="PATH", help="Target repository root (omit to serve hub directly)")
    serve_p.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Hub port on 127.0.0.1 (default: {DEFAULT_PORT})")
    serve_p.add_argument("--open", action="store_true", help="Open the workspace URL in the default browser")
    serve_p.add_argument("--daemon", action="store_true", help="Start detached in the background and print startup JSON")
    serve_p.add_argument(
        "--idle-timeout",
        type=float,
        default=DEFAULT_IDLE_TIMEOUT_SECONDS,
        help="Shut down after this many idle seconds with no open clients (0 disables; default: 1200)",
    )

    args = parser.parse_args(argv)
    if args.command == "serve" and (args.daemon or args.open) and args.repo is None:
        parser.error("--daemon and --open require --repo.")

    repo_root = Path(args.repo).resolve() if args.repo is not None else None
    if repo_root is not None and not repo_root.is_dir():
        print(f"Error: repository path is not a directory: {repo_root}", file=sys.stderr)
        return 1

    if args.command == "push":
        assert repo_root is not None
        return cmd_push(repo_root, args.lesson_file, port=args.port, idle_timeout=args.idle_timeout)
    return cmd_serve(
        repo_root,
        port=args.port,
        open_browser=args.open,
        daemon=args.daemon,
        idle_timeout=args.idle_timeout,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
