#!/usr/bin/env python3
"""Mentor state helper: external learning memory in $MENTOR_HOME backed by repopin."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

REPO_ROOT_DIR = Path(__file__).resolve().parents[3]
VENV_DIR = REPO_ROOT_DIR / ".venv"
VENV_PYTHON = VENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
UNSAFE_NAME_CHARS = set('<>:"/\\|?*')

COMPETENCIES_TEMPLATE = textwrap.dedent("""\
    # General Competencies

    Durable cross-repository technical understanding and mental models. Keep entries concise and evidence-based.

    Solid:

    Developing:

    Learning Goals:
""")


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

from repopin import CheckpointStore, RepoIdentity, RepoPinError, identify  # noqa: E402


def emit_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2))


def mentor_home_dir() -> Path:
    return Path(os.environ.get("MENTOR_HOME") or Path.home() / ".mentor").expanduser()


def safe_name(name: str) -> str:
    cleaned = "".join("-" if (c in UNSAFE_NAME_CHARS or ord(c) < 32) else c for c in name)
    return cleaned.strip(" .") or "repo"


def ensure_home(mentor_home: Path) -> None:
    (mentor_home / "repos").mkdir(parents=True, exist_ok=True)
    for path, content in (
        (mentor_home / "competencies.md", COMPETENCIES_TEMPLATE),
        (mentor_home / "state.json", "{}\n"),
    ):
        try:
            with path.open("x", encoding="utf-8") as fh:
                fh.write(content)
        except FileExistsError:
            pass


def resolve_repo_file(repos_dir: Path, ident: RepoIdentity) -> tuple[Path, Path | None]:
    target_name = (
        f"{safe_name(ident.name)}--{ident.root_short}.md"
        if ident.root_short
        else f"{safe_name(ident.name)}--init-{ident.path_id}.md"
    )
    target_path = repos_dir / target_name
    if ident.root_short and repos_dir.is_dir():
        root_suffix = f"--{ident.root_short}.md"
        init_suffix = f"--init-{ident.path_id}.md"
        entries = sorted(p for p in repos_dir.iterdir() if p.is_file())
        matches = [p for p in entries if p.name.endswith(root_suffix)]
        if matches:
            return matches[0], None
        init_matches = [p for p in entries if p.name.endswith(init_suffix)]
        if init_matches:
            return init_matches[0], target_path
    return target_path, None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="catchup-state.py",
        description="Inspect repository drift and save learning state in $MENTOR_HOME (default ~/.mentor).",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="Initialize $MENTOR_HOME (repos/, competencies.md, state.json)")

    status_p = sub.add_parser("status", help="Inspect repository state and drift since last save")
    status_p.add_argument("--repo", dest="target_dir", default=None, metavar="PATH", help="Target directory path")

    save_p = sub.add_parser("save", help="Ensure $MENTOR_HOME, migrate init notes if needed, and record HEAD")
    save_p.add_argument("--repo", dest="target_dir", default=None, metavar="PATH", help="Target directory path")

    args = parser.parse_args(argv)
    mentor_home = mentor_home_dir()
    repos_dir = mentor_home / "repos"
    base = {
        "mentor_home": str(mentor_home),
        "competencies_file": str(mentor_home / "competencies.md"),
        "state_file": str(mentor_home / "state.json"),
    }
    try:
        if args.command == "init":
            ensure_home(mentor_home)
            emit_json({**base, "status": "initialized"})
            return 0

        store = CheckpointStore(mentor_home / "state.json", allow_non_git=True)
        if args.command == "status":
            st = store.status(args.target_dir)
            repo_file, _ = resolve_repo_file(repos_dir, st.identity)
            initialized = repo_file.is_file()
            emit_json({
                **base,
                "name": st.identity.name,
                "stable_id": st.identity.stable_id,
                "is_git": st.identity.is_git,
                "toplevel": str(st.identity.toplevel) if st.identity.toplevel is not None else None,
                "repo_file": str(repo_file),
                "initialized": initialized,
                "branch": st.worktree.branch,
                "head": st.worktree.head,
                "saved_head": st.saved_head if initialized else "",
                "dirty": st.worktree.dirty,
                "dirty_files": st.worktree.dirty_files,
                "dirty_truncated": st.worktree.dirty_truncated,
                "drift": st.drift.to_dict() if initialized else {"status": "none"},
            })
            return 0

        ensure_home(mentor_home)
        ident = identify(args.target_dir, allow_non_git=True)
        assert ident is not None
        repo_file, migrate_to = resolve_repo_file(repos_dir, ident)
        if migrate_to is not None and repo_file.is_file() and not migrate_to.exists():
            repo_file.rename(migrate_to)
            repo_file = migrate_to

        if repo_file.is_file():
            rec = store.record(args.target_dir)
            saved_head = rec.saved_head
            migrated_from = rec.migrated_from
        else:
            store.clear(args.target_dir)
            saved_head = ""
            migrated_from = ""

        emit_json({
            **base,
            "stable_id": ident.stable_id,
            "repo_file": str(repo_file),
            "initialized": repo_file.is_file(),
            "saved_head": saved_head,
            "migrated_from": migrated_from,
        })
        return 0
    except (RepoPinError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
