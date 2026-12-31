#!/usr/bin/env python3
"""Mentor state helper: flat external memory in $MENTOR_HOME with real repo
names keyed by immutable Git root commit (or path-bound init key before commit
1), read-only drift checks, and one-step save/commit (never mutating the target
repository).
"""

from __future__ import annotations

import argparse
import json
import sys
import textwrap
from pathlib import Path
from typing import Any

REPO_ROOT_DIR = Path(__file__).resolve().parents[3]
if str(REPO_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT_DIR))

import mentor_common as mc  # noqa: E402

STATE_PATHS = ("competencies.md", "state.json", "repos")

COMPETENCIES_TEMPLATE = textwrap.dedent("""\
    # General Competencies

    Durable cross-repository technical understanding and mental models. Keep entries concise and evidence-based.

    Solid:

    Developing:

    Learning Goals:
""")


def emit_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2))


def read_state(state_file: Path) -> dict[str, str]:
    if not state_file.exists():
        return {}
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Error: cannot read state file {state_file}: {exc}", file=sys.stderr)
        sys.exit(1)
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        print(f"Error: state file {state_file} must map repo keys to commit SHA strings.", file=sys.stderr)
        sys.exit(1)
    return data


def resolve_repo(mentor_home: Path, target_dir: str | None) -> tuple[dict[str, Any], dict[str, str], str, str]:
    ident = mc.repo_identity(target_dir)
    if ident is None:
        print("Error: not inside a Git repository.", file=sys.stderr)
        sys.exit(1)

    safe_name = ident["safe_name"]
    path_id = ident["path_id"]
    root_short = ident["root_short"]
    repos_dir = mentor_home / "repos"
    state_file = mentor_home / "state.json"
    state = read_state(state_file)

    migrate_from = ""
    target_key = f"{safe_name}--{root_short}" if root_short else f"{safe_name}--init-{path_id}"

    if root_short:
        suffix = f"--{root_short}"
        init_suffix = f"--init-{path_id}"
        matching_files = sorted(repos_dir.glob(f"*{suffix}.md")) if repos_dir.is_dir() else []
        matching_state = sorted(k for k in state if k.endswith(suffix))
        init_files = sorted(repos_dir.glob(f"*{init_suffix}.md")) if repos_dir.is_dir() else []
        init_state = sorted(k for k in state if k.endswith(init_suffix))
        if matching_files:
            repo_key = matching_files[0].stem
        elif matching_state:
            repo_key = matching_state[0]
        elif init_files:
            repo_key = init_files[0].stem
            migrate_from = repo_key
        elif init_state:
            repo_key = init_state[0]
            migrate_from = repo_key
        else:
            repo_key = target_key
    else:
        repo_key = target_key

    repo_info: dict[str, Any] = {
        "mentor_home": str(mentor_home),
        "competencies_file": str(mentor_home / "competencies.md"),
        "state_file": str(state_file),
        "repo_name": ident["repo_name"],
        "repo_key": repo_key,
        "repo_file": str(repos_dir / f"{repo_key}.md"),
        "repo_toplevel": ident["toplevel"],
    }
    return repo_info, state, migrate_from, target_key


def compute_drift(base_sha: str, head_sha: str, target_dir: str | None) -> dict[str, Any]:
    if not head_sha:
        return {"status": "none"}
    base_full = mc.git_out(["rev-parse", "--verify", f"{base_sha}^{{commit}}"], target_dir) if base_sha else ""
    if base_full == head_sha:
        return {"status": "none"}
    if not base_full:
        commits_out = mc.git_out(["log", "--oneline", "-n", "20", head_sha], target_dir)
        return {"status": "changed", "commits": commits_out.splitlines() if commits_out else []}

    commits_out = mc.git_out(["log", "--left-right", "--oneline", "-n", "20", f"{base_full}...{head_sha}"], target_dir)
    diff_res = mc.run_git(["diff", "--stat=1000,1000", f"{base_full}..{head_sha}"], target_dir)
    diff_stat = diff_res.stdout.rstrip() if diff_res.returncode == 0 else ""
    return {
        "status": "changed",
        "commits": commits_out.splitlines() if commits_out else [],
        "diff_stat": diff_stat,
    }


def ensure_home(mentor_home: Path) -> None:
    (mentor_home / "repos").mkdir(parents=True, exist_ok=True)
    if not (mentor_home / ".git").exists():
        mc.run_git(["init", "-q"], mentor_home, check=True)
        for key, value in (("user.name", "Mentor"), ("user.email", "mentor@local")):
            if not mc.git_out(["config", key], mentor_home):
                mc.run_git(["config", key, value], mentor_home, check=True)
    comp_file = mentor_home / "competencies.md"
    if not comp_file.is_file():
        comp_file.write_text(COMPETENCIES_TEMPLATE, encoding="utf-8")
    state_file = mentor_home / "state.json"
    if not state_file.exists():
        mc.write_json_atomic(state_file, {}, sort_keys=True)


def commit_home(mentor_home: Path, message: str) -> tuple[str, str]:
    if not mc.git_out(["status", "--porcelain", "--", *STATE_PATHS], mentor_home):
        return "noop", ""
    mc.run_git(["add", "--", *STATE_PATHS], mentor_home, check=True)
    mc.run_git(
        ["-c", "commit.gpgsign=false", "commit", "-q", "--no-verify", "-m", message or "catchup: save learning state"],
        mentor_home,
        check=True,
    )
    return "committed", mc.git_out(["rev-parse", "--short", "HEAD"], mentor_home, check=True)


def cmd_init(mentor_home: Path) -> None:
    try:
        ensure_home(mentor_home)
        status, sha = commit_home(mentor_home, "init mentor home")
        payload: dict[str, Any] = {
            "mentor_home": str(mentor_home),
            "competencies_file": str(mentor_home / "competencies.md"),
            "state_file": str(mentor_home / "state.json"),
            "status": status,
        }
        if sha:
            payload["sha"] = sha
        emit_json(payload)
    except OSError as exc:
        print(f"Error: cannot initialize {mentor_home}: {exc}", file=sys.stderr)
        sys.exit(1)


def cmd_status(mentor_home: Path, target_dir: str | None) -> None:
    repo, state, _migrate_from, _target_key = resolve_repo(mentor_home, target_dir)

    head_full = mc.git_out(["rev-parse", "--verify", "HEAD"], target_dir)
    branch = mc.git_out(["symbolic-ref", "--short", "HEAD"], target_dir) or ("(detached)" if head_full else "(unborn)")
    status_res = mc.run_git(["status", "--porcelain"], target_dir)
    dirty_lines = status_res.stdout.splitlines() if status_res.returncode == 0 else []

    repo_key = repo["repo_key"]
    saved_head = state.get(repo_key, "")
    initialized = Path(repo["repo_file"]).is_file()
    drift = compute_drift(saved_head, head_full, target_dir) if initialized else {"status": "none"}

    emit_json({
        **repo,
        "initialized": initialized,
        "branch": branch,
        "head": head_full,
        "saved_head": saved_head,
        "dirty": bool(dirty_lines),
        "dirty_files": dirty_lines[:30],
        "dirty_truncated": max(0, len(dirty_lines) - 30),
        "drift": drift,
    })


def cmd_save(mentor_home: Path, target_dir: str | None, message: str) -> None:
    try:
        ensure_home(mentor_home)
        repo, state, migrate_from, target_key = resolve_repo(mentor_home, target_dir)
        repos_dir = mentor_home / "repos"

        if migrate_from and migrate_from != target_key:
            old_file = repos_dir / f"{migrate_from}.md"
            new_file = repos_dir / f"{target_key}.md"
            if old_file.is_file() and not new_file.exists():
                old_file.rename(new_file)
            state.pop(migrate_from, None)
            repo_key = target_key
            repo_file = new_file
        else:
            repo_key = repo["repo_key"]
            repo_file = Path(repo["repo_file"])

        head_full = mc.git_out(["rev-parse", "--verify", "HEAD"], target_dir)
        if repo_file.is_file():
            state[repo_key] = head_full
            saved_head = head_full
        else:
            state.pop(repo_key, None)
            saved_head = ""

        mc.write_json_atomic(mentor_home / "state.json", state, sort_keys=True)
        status, sha = commit_home(mentor_home, message)
        payload: dict[str, Any] = {
            "mentor_home": str(mentor_home),
            "competencies_file": str(mentor_home / "competencies.md"),
            "state_file": str(mentor_home / "state.json"),
            "repo_key": repo_key,
            "repo_file": str(repo_file),
            "saved_head": saved_head,
            "status": status,
        }
        if sha:
            payload["sha"] = sha
        emit_json(payload)
    except OSError as exc:
        print(f"Error: cannot save state in {mentor_home}: {exc}", file=sys.stderr)
        sys.exit(1)


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(
        prog="catchup-state.py",
        description="Inspect repository drift and save learning state in $MENTOR_HOME (default ~/.mentor).",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="Initialize $MENTOR_HOME (repos/, competencies.md, state.json, .git)")
    status_parser = sub.add_parser("status", help="Inspect repository state and drift since last save")
    status_parser.add_argument("--repo", dest="target_dir", default=None, metavar="PATH", help="Target Git repository path")
    save_parser = sub.add_parser("save", help="Ensure $MENTOR_HOME, record HEAD in state.json if initialized, and commit")
    save_parser.add_argument("--repo", dest="target_dir", default=None, metavar="PATH", help="Target Git repository path")
    save_parser.add_argument("message", nargs="?", default="")

    args = parser.parse_args(argv)
    mentor_home = mc.mentor_home()
    if args.command == "init":
        cmd_init(mentor_home)
    elif args.command == "status":
        cmd_status(mentor_home, args.target_dir)
    else:
        cmd_save(mentor_home, args.target_dir, args.message)


if __name__ == "__main__":
    main(sys.argv[1:])
