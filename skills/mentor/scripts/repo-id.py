#!/usr/bin/env python3
"""Print a stable JSON repository identity (root commit prefix + canonical name)."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=5,
        check=False,
    )
    return res.stdout.strip() if res.returncode == 0 else ""


def repo_id(path: Path | str = ".") -> dict[str, str]:
    target = Path(path).expanduser().resolve()
    if not target.is_dir():
        raise ValueError(f"not a directory: {target}")
    common = _git(target, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common:
        return {"id": "", "name": target.name or "repo"}
    common_path = Path(common).resolve()
    canonical = common_path.parent if common_path.name == ".git" else common_path
    name = (canonical.name if common_path.name == ".git" else canonical.name.removesuffix(".git")) or "repo"
    roots = _git(target, "rev-list", "--first-parent", "--max-parents=0", "HEAD").splitlines()
    return {"id": roots[0].strip()[:12] if roots else "", "name": name}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print stable Git repository ID and name as JSON.")
    parser.add_argument("path", nargs="?", default=".", help="Target directory path (default: '.')")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(repo_id(args.path)))
        return 0
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
