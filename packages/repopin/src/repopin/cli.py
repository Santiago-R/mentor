"""JSON CLI for repopin."""

from __future__ import annotations

import argparse
import json
import sys

from repopin.core import RepoPinError, identify


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="repopin",
        description="Worktree-, rename-, and pre-Git-safe repository identity.",
    )
    parser.add_argument("--repo", default=None, metavar="PATH", help="Target directory path")
    parser.add_argument("--allow-non-git", action="store_true", help="Allow pre-Git directories")
    args = parser.parse_args(argv)

    try:
        ident = identify(args.repo, allow_non_git=args.allow_non_git)
        if ident is None:
            print("Error: not inside a Git repository.", file=sys.stderr)
            return 1
        print(json.dumps(ident.to_dict(), indent=2))
        return 0
    except (RepoPinError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
