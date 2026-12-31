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
    parser = argparse.ArgumentParser(
        prog="repopin",
        description="Stable Git/pre-Git repository identity and external commit drift checkpoints.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    id_parser = sub.add_parser("id", help="Print repository identity as JSON")
    id_parser.add_argument("--repo", default=None, metavar="PATH", help="Target directory path")
    id_parser.add_argument("--allow-non-git", action="store_true", help="Emit a path-bound identity outside Git repos")

    for name, help_text in (
        ("status", "Inspect working tree and commit drift since last recorded checkpoint"),
        ("record", "Record the current committed HEAD into the checkpoint state file"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--state", required=True, metavar="FILE", help="Path to checkpoint JSON file")
        p.add_argument("--repo", default=None, metavar="PATH", help="Target repository path")
        p.add_argument("--artifacts-dir", default=None, metavar="DIR", help="Optional sidecar artifacts directory")
        p.add_argument("--artifact-suffix", default=".md", help="Sidecar artifact filename suffix (default: .md)")
        p.add_argument("--allow-non-git", action="store_true", help="Allow pre-Git directories")
        if name == "record":
            p.add_argument("--require-artifact", action="store_true", help="Only persist checkpoint if sidecar artifact exists")

    args = parser.parse_args(argv)
    try:
        if args.command == "id":
            ident = identify(args.repo, allow_non_git=args.allow_non_git)
            if ident is None:
                print("Error: not inside a Git repository.", file=sys.stderr)
                return 1
            _emit(ident.to_dict())
            return 0

        store = CheckpointStore(
            args.state,
            artifacts_dir=args.artifacts_dir,
            artifact_suffix=args.artifact_suffix,
            allow_non_git=args.allow_non_git,
        )
        if args.command == "status":
            _emit(store.status(args.repo).to_dict())
        else:
            _emit(store.record(args.repo, require_artifact=args.require_artifact).to_dict())
        return 0
    except (RepoPinError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
