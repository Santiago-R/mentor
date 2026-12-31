"""JSON CLI for localpane (push stays stdlib-only)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from localpane.client import PushError, push


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="localpane",
        description="Push JSON state to and serve an ephemeral companion UI on localhost.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    push_p = sub.add_parser("push", help="Push JSON state (from file or stdin) to a running pane or SQLite cache")
    push_p.add_argument("--app", required=True, help="Application cache namespace")
    push_p.add_argument("--key", default="default", help="Instance key (default: 'default')")
    push_p.add_argument("--store-key", default=None, help="History store key (defaults to --key)")
    push_p.add_argument("--state-path", default="/api/state", help="State endpoint path (default: /api/state)")
    push_p.add_argument("--history-limit", type=int, default=1, help="Number of history entries to keep (default: 1)")
    push_p.add_argument("json_file", nargs="?", default=None, help="JSON file path (omit or '-' for stdin)")

    serve_p = sub.add_parser("serve", help="Serve a static UI with live SSE updates on 127.0.0.1")
    serve_p.add_argument("--app", required=True, help="Application cache namespace")
    serve_p.add_argument("--key", default="default", help="Instance key (default: 'default')")
    serve_p.add_argument("--store-key", default=None, help="History store key (defaults to --key)")
    serve_p.add_argument("--static", dest="static_dir", required=True, help="Static assets directory to serve at /")
    serve_p.add_argument("--state-path", default="/api/state", help="State endpoint path (default: /api/state)")
    serve_p.add_argument("--events-path", default="/events", help="SSE endpoint path (default: /events)")
    serve_p.add_argument("--event-name", default="state", help="SSE event name (default: state)")
    serve_p.add_argument("--history-limit", type=int, default=1, help="Number of history entries to keep (default: 1)")
    serve_p.add_argument("--port", type=int, default=0, help="Port on 127.0.0.1 (default: 0 ephemeral)")
    serve_p.add_argument("--open", action="store_true", help="Open URL in default browser")
    serve_p.add_argument("--idle-timeout", type=float, default=1200.0, help="Idle auto-exit timeout in seconds (0 disables)")

    args = parser.parse_args(argv)
    if args.command == "push":
        try:
            raw = (
                Path(args.json_file).read_text(encoding="utf-8")
                if args.json_file and args.json_file != "-"
                else sys.stdin.read()
            )
            payload = json.loads(raw)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        try:
            res = push(
                args.app,
                payload,
                key=args.key,
                store_key=args.store_key,
                state_path=args.state_path,
                history_limit=args.history_limit,
            )
        except (PushError, ValueError, OSError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(res.to_dict()), flush=True)
        return 0

    from localpane.server import LocalPane

    pane = LocalPane(
        args.app,
        key=args.key,
        store_key=args.store_key,
        static_dir=args.static_dir,
        state_path=args.state_path,
        events_path=args.events_path,
        event_name=args.event_name,
        history_limit=args.history_limit,
        idle_timeout=args.idle_timeout,
    )
    pane.run(port=args.port, open=args.open)
    return 0


if __name__ == "__main__":
    sys.exit(main())
