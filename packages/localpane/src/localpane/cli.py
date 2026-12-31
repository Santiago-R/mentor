"""JSON CLI for localpane (push and --daemon stay stdlib-only)."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import webbrowser
from pathlib import Path

from localpane.client import PushError, find_server, push, spawn_detached


def _serve_argv(args: argparse.Namespace) -> list[str]:
    cmd = [sys.executable, "-m", "localpane.cli", "serve", args.app]
    for flag, val in (
        ("--key", args.key),
        ("--store-key", args.store_key),
        ("--static", args.static_dir),
        ("--history-limit", args.history_limit),
        ("--port", args.port),
        ("--idle-timeout", args.idle_timeout),
        ("--cache-dir", args.cache_dir),
    ):
        if val is not None:
            cmd.extend([flag, str(val)])
    return cmd


def main(argv: list[str] | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("app", help="Application cache namespace")
    common.add_argument("--key", default="default", help="Instance key (default: 'default')")
    common.add_argument("--store-key", default=None, help="History store key (defaults to --key)")
    common.add_argument("--static", dest="static_dir", default=None, help="Static assets directory to serve at /")
    common.add_argument("--history-limit", type=int, default=1, help="Number of history entries to keep (default: 1)")
    common.add_argument("--port", type=int, default=0, help="Port on 127.0.0.1 (default: 0 ephemeral)")
    common.add_argument("--open", action="store_true", help="Open URL in default browser")
    common.add_argument("--idle-timeout", type=float, default=1200.0, help="Idle auto-exit timeout in seconds (0 disables)")
    common.add_argument("--cache-dir", default=None, help="Override cache directory")

    parser = argparse.ArgumentParser(
        prog="localpane",
        description="Push JSON state to and serve an ephemeral companion UI on localhost.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    push_p = sub.add_parser(
        "push",
        parents=[common],
        help="Push JSON state (from file or stdin); auto-starts detached if --static is given",
    )
    push_p.add_argument("json_file", nargs="?", default=None, help="JSON file path (omit or '-' for stdin)")

    serve_p = sub.add_parser(
        "serve",
        parents=[common],
        help="Serve an ephemeral companion UI with live SSE updates on 127.0.0.1",
    )
    serve_p.add_argument("--daemon", action="store_true", help="Start detached in the background and print startup JSON")

    args = parser.parse_args(argv)
    try:
        if args.command == "push":
            if args.static_dir is not None and not Path(args.static_dir).is_dir():
                raise FileNotFoundError(f"static directory does not exist: {args.static_dir}")
            raw = (
                Path(args.json_file).read_text(encoding="utf-8")
                if args.json_file and args.json_file != "-"
                else sys.stdin.read()
            )
            payload = json.loads(raw)
            start_argv = _serve_argv(args) if args.static_dir is not None else None
            res = push(
                args.app,
                payload,
                key=args.key,
                store_key=args.store_key,
                history_limit=args.history_limit,
                cache_dir=args.cache_dir,
                start_argv=start_argv,
            )
            if args.open and res.url:
                webbrowser.open(res.url)
            print(json.dumps(res.to_dict()), flush=True)
            return 0

        if args.daemon:
            existing = find_server(args.app, key=args.key, cache_dir=args.cache_dir)
            if existing is not None and (args.port == 0 or existing.port == args.port):
                info: dict[str, object] = {"port": existing.port, "url": existing.url, "reused": True}
            else:
                if args.static_dir is not None and not Path(args.static_dir).is_dir():
                    raise FileNotFoundError(f"static directory does not exist: {args.static_dir}")
                info = spawn_detached(_serve_argv(args))
            if args.open:
                webbrowser.open(str(info["url"]))
            print(json.dumps(info), flush=True)
            return 0

        from localpane.server import LocalPane

        pane = LocalPane(
            args.app,
            key=args.key,
            store_key=args.store_key,
            static_dir=args.static_dir,
            history_limit=args.history_limit,
            idle_timeout=args.idle_timeout,
            cache_dir=args.cache_dir,
        )
        pane.run(port=args.port, open=args.open)
        return 0
    except (PushError, json.JSONDecodeError, OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
