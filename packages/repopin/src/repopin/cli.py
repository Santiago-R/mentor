"""JSON CLI for repopin."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from repopin.core import CheckpointStore, RepoPinError, identify


def _emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2))


def main(argv: list[str] | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--repo", default=None, metavar="PATH", help="Target directory path")
    common.add_argument("--allow-non-git", action="store_true", help="Allow pre-Git directories")

    state_common = argparse.ArgumentParser(add_help=False, parents=[common])
    state_common.add_argument("--state", required=True, metavar="FILE", help="Path to checkpoint JSON file")

    parser = argparse.ArgumentParser(
        prog="repopin",
        description="Stable Git/pre-Git repository identity and external drift checkpoints.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("id", parents=[common], help="Print repository identity as JSON")

    status_parser = sub.add_parser(
        "status",
        parents=[state_common],
        help="Inspect working tree and commit drift since last recorded checkpoint",
    )
    status_parser.add_argument("--max-dirty", type=int, default=30, help="Maximum dirty files to include (default: 30)")
    status_parser.add_argument("--max-commits", type=int, default=20, help="Maximum drift commits to include (default: 20)")

    sub.add_parser("record", parents=[state_common], help="Record the current committed HEAD into the checkpoint state file")

    args = parser.parse_args(argv)
    try:
        if args.command == "id":
            ident = identify(args.repo, allow_non_git=args.allow_non_git)
            if ident is None:
                print("Error: not inside a Git repository.", file=sys.stderr)
                return 1
            _emit(ident.to_dict())
            return 0

        store = CheckpointStore(args.state, allow_non_git=args.allow_non_git)
        if args.command == "status":
            _emit(store.status(args.repo, max_dirty=args.max_dirty, max_commits=args.max_commits).to_dict())
        else:
            _emit(store.record(args.repo).to_dict())
        return 0
    except (RepoPinError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
