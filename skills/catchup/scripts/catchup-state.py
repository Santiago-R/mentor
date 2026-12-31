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
STATE_PATHS = ("competencies.md", "state.json", "repos")

COMPETENCIES_TEMPLATE = textwrap.dedent("""\
    # General Competencies

    Durable cross-repository technical understanding and mental models. Keep entries concise and evidence-based.

    Solid:

    Developing:

    Learning Goals:
""")


def ensure_venv_python() -> None:
    if VENV_PYTHON.is_file() and Path(sys.prefix).resolve() != VENV_DIR.resolve():
        script = str(Path(__file__).resolve())
        if os.name == "nt":
            sys.exit(subprocess.call([str(VENV_PYTHON), script, *sys.argv[1:]]))
        os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), script, *sys.argv[1:]])


def emit_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2))


def mentor_home_dir() -> Path:
    return Path(os.environ.get("MENTOR_HOME") or Path.home() / ".mentor").expanduser()


def ensure_home(mentor_home: Path) -> None:
    from repopin import git_out, run_git, write_json_atomic

    (mentor_home / "repos").mkdir(parents=True, exist_ok=True)
    if not (mentor_home / ".git").exists():
        run_git(["init", "-q"], mentor_home, check=True)
        for key, value in (("user.name", "Mentor"), ("user.email", "mentor@local")):
            if not git_out(["config", key], mentor_home):
                run_git(["config", key, value], mentor_home, check=True)
    comp_file = mentor_home / "competencies.md"
    if not comp_file.is_file():
        comp_file.write_text(COMPETENCIES_TEMPLATE, encoding="utf-8")
    state_file = mentor_home / "state.json"
    if not state_file.exists():
        write_json_atomic(state_file, {}, sort_keys=True)


def commit_home(mentor_home: Path, message: str) -> tuple[str, str]:
    from repopin import git_out, run_git

    if not git_out(["status", "--porcelain", "--", *STATE_PATHS], mentor_home):
        return "noop", ""
    run_git(["add", "--", *STATE_PATHS], mentor_home, check=True)
    run_git(
        ["-c", "commit.gpgsign=false", "commit", "-q", "--no-verify", "-m", message or "catchup: save learning state"],
        mentor_home,
        check=True,
    )
    return "committed", run_git(["rev-parse", "--short", "HEAD"], mentor_home, check=True).stdout.strip()


def make_store(mentor_home: Path):
    from repopin import CheckpointStore

    return CheckpointStore(mentor_home / "state.json", artifacts_dir=mentor_home / "repos", artifact_suffix=".md")


def main(argv: list[str] | None = None) -> int:
    ensure_venv_python()
    from repopin import RepoPinError

    parser = argparse.ArgumentParser(
        prog="catchup-state.py",
        description="Inspect repository drift and save learning state in $MENTOR_HOME (default ~/.mentor).",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="Initialize $MENTOR_HOME (repos/, competencies.md, state.json, .git)")
    status_p = sub.add_parser("status", help="Inspect repository state and drift since last save")
    status_p.add_argument("--repo", dest="target_dir", default=None, metavar="PATH", help="Target Git repository path")
    save_p = sub.add_parser("save", help="Ensure $MENTOR_HOME, record HEAD in state.json if initialized, and commit")
    save_p.add_argument("--repo", dest="target_dir", default=None, metavar="PATH", help="Target Git repository path")
    save_p.add_argument("message", nargs="?", default="")
    args = parser.parse_args(argv)

    mentor_home = mentor_home_dir()
    base = {
        "mentor_home": str(mentor_home),
        "competencies_file": str(mentor_home / "competencies.md"),
        "state_file": str(mentor_home / "state.json"),
    }
    try:
        if args.command == "init":
            ensure_home(mentor_home)
            status, sha = commit_home(mentor_home, "init mentor home")
            emit_json({**base, "status": status, **({"sha": sha} if sha else {})})
            return 0

        store = make_store(mentor_home)
        if args.command == "status":
            st = store.status(args.target_dir)
            emit_json({
                **base,
                "repo_name": st.identity.name,
                "repo_key": st.repo_key,
                "repo_file": str(st.artifact_path),
                "repo_toplevel": str(st.identity.toplevel or ""),
                "initialized": st.has_artifact,
                "branch": st.worktree.branch,
                "head": st.worktree.head,
                "saved_head": st.saved_head,
                "dirty": st.worktree.dirty,
                "dirty_files": st.worktree.dirty_files,
                "dirty_truncated": st.worktree.dirty_truncated,
                "drift": st.drift.to_dict(),
            })
            return 0

        ensure_home(mentor_home)
        rec = store.record(args.target_dir, require_artifact=True)
        status, sha = commit_home(mentor_home, args.message)
        emit_json({
            **base,
            "repo_key": rec.repo_key,
            "repo_file": str(rec.artifact_path),
            "saved_head": rec.saved_head,
            "status": status,
            **({"sha": sha} if sha else {}),
        })
        return 0
    except (RepoPinError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
