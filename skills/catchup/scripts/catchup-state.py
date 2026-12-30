#!/usr/bin/env python3
"""Mentor state helper: flat external memory in $MENTOR_HOME with real repo
names keyed by immutable Git root commit, read-only drift checks, and one-step
save/commit (never mutating the target repository).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

UNSAFE_NAME_CHARS = set('<>:"/\\|?*')

COMPETENCIES_TEMPLATE = textwrap.dedent("""\
    # General Competencies

    Durable cross-repository technical understanding and mental models. Keep entries concise and evidence-based.

    Solid:

    Developing:

    Learning Goals:
""")


def run_git(args: list[str], cwd: Path | str | None = None, check: bool = False) -> subprocess.CompletedProcess[str]:
    cmd = ["git", *(["-C", str(cwd)] if cwd is not None else []), *args]
    res = subprocess.run(cmd, text=True, encoding="utf-8", errors="replace", capture_output=True, check=False)
    if check and res.returncode != 0:
        detail = res.stderr.strip() or res.stdout.strip() or f"git {' '.join(args)} failed (exit {res.returncode})"
        print(f"Error: {detail}", file=sys.stderr)
        sys.exit(res.returncode)
    return res


def git_out(args: list[str], cwd: Path | str | None = None, check: bool = False) -> str:
    res = run_git(args, cwd, check=check)
    return res.stdout.strip() if res.returncode == 0 else ""


def emit_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2))


def safe_repo_name(name: str) -> str:
    cleaned = "".join("-" if (c in UNSAFE_NAME_CHARS or ord(c) < 32) else c for c in name)
    return cleaned.strip(" .") or "repo"


def read_state(state_file: Path) -> dict[str, dict[str, str]]:
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {
                str(k): {"head": str(v.get("head") or "")}
                for k, v in data.items()
                if isinstance(v, dict)
            }
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def write_state(state_file: Path, state: dict[str, dict[str, str]]) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def resolve_repo(mentor_home: Path, target_dir: str | None) -> tuple[dict[str, Any], dict[str, dict[str, str]], str, str]:
    toplevel = git_out(["rev-parse", "--show-toplevel"], target_dir)
    if not toplevel:
        print("Error: not inside a Git repository.", file=sys.stderr)
        sys.exit(1)

    common = Path(git_out(["rev-parse", "--git-common-dir"], target_dir, check=True))
    if not common.is_absolute():
        common = (Path(target_dir) if target_dir else Path.cwd()) / common
    common = common.resolve()
    repo_name = common.parent.name if common.name == ".git" else common.name.removesuffix(".git")
    safe_name = safe_repo_name(repo_name)

    roots = sorted(ln.strip() for ln in git_out(["rev-list", "--max-parents=0", "HEAD"], target_dir).splitlines() if ln.strip())
    root_short = roots[0][:8] if roots else ""
    repos_dir = mentor_home / "repos"
    state_file = mentor_home / "state.json"
    state = read_state(state_file)

    unborn_key = ""
    target_key = f"{safe_name}--{root_short}" if root_short else f"{safe_name}--unborn"

    if root_short:
        suffix = f"--{root_short}"
        matching_files = sorted(repos_dir.glob(f"*{suffix}.md")) if repos_dir.is_dir() else []
        matching_state = sorted(k for k in state if k.endswith(suffix))
        unborn_candidate = f"{safe_name}--unborn"
        unborn_file = repos_dir / f"{unborn_candidate}.md"
        if matching_files:
            repo_key = matching_files[0].stem
        elif matching_state:
            repo_key = matching_state[0]
        elif unborn_file.is_file() or unborn_candidate in state:
            repo_key = unborn_candidate
            unborn_key = unborn_candidate
        else:
            repo_key = target_key
    else:
        repo_key = target_key

    repo_info: dict[str, Any] = {
        "mentor_home": str(mentor_home),
        "competencies_file": str(mentor_home / "competencies.md"),
        "state_file": str(state_file),
        "repo_name": repo_name,
        "repo_key": repo_key,
        "repo_file": str(repos_dir / f"{repo_key}.md"),
        "repo_toplevel": toplevel,
    }
    return repo_info, state, unborn_key, target_key


def compute_drift(base_sha: str, head_sha: str, target_dir: str | None) -> dict[str, Any]:
    if not head_sha:
        return {"status": "none"}
    base_full = git_out(["rev-parse", "--verify", f"{base_sha}^{{commit}}"], target_dir) if base_sha else ""
    if base_full == head_sha:
        return {"status": "none"}
    if not base_full:
        commits_out = git_out(["log", "--oneline", "-n", "20", head_sha], target_dir)
        return {"status": "changed", "commits": commits_out.splitlines() if commits_out else []}

    commits_out = git_out(["log", "--oneline", "-n", "20", f"{base_full}..{head_sha}"], target_dir)
    if not commits_out:
        commits_out = git_out(["log", "--left-right", "--oneline", "-n", "20", f"{base_full}...{head_sha}"], target_dir)
    diff_stat = git_out(["diff", "--stat=1000,1000", f"{base_full}..{head_sha}"], target_dir)
    return {
        "status": "changed",
        "commits": commits_out.splitlines() if commits_out else [],
        "diff_stat": diff_stat,
    }


def ensure_home(mentor_home: Path) -> None:
    (mentor_home / "repos").mkdir(parents=True, exist_ok=True)
    if not (mentor_home / ".git").exists():
        run_git(["init", "-q"], mentor_home, check=True)
    comp_file = mentor_home / "competencies.md"
    if not comp_file.is_file():
        comp_file.write_text(COMPETENCIES_TEMPLATE, encoding="utf-8")


def commit_home(mentor_home: Path, message: str) -> tuple[str, str]:
    if not git_out(["status", "--porcelain"], mentor_home):
        return "noop", ""
    run_git(["add", "-A"], mentor_home, check=True)
    git_args = [
        "-c",
        "commit.gpgsign=false",
        *(["-c", "user.name=Mentor"] if not git_out(["config", "user.name"], mentor_home) else []),
        *(["-c", "user.email=mentor@local"] if not git_out(["config", "user.email"], mentor_home) else []),
    ]
    run_git([*git_args, "commit", "-q", "--no-verify", "-m", message or "catchup: save learning state"], mentor_home, check=True)
    return "committed", git_out(["rev-parse", "--short", "HEAD"], mentor_home, check=True)


def cmd_status(mentor_home: Path, target_dir: str | None) -> None:
    repo, state, _unborn_key, _target_key = resolve_repo(mentor_home, target_dir)

    head_full = git_out(["rev-parse", "--verify", "HEAD"], target_dir)
    branch = git_out(["symbolic-ref", "--short", "HEAD"], target_dir) or ("(detached)" if head_full else "(unborn)")
    status_res = run_git(["status", "--porcelain"], target_dir)
    dirty_lines = status_res.stdout.splitlines() if status_res.returncode == 0 else []

    repo_key = repo["repo_key"]
    saved_head = state.get(repo_key, {}).get("head", "")
    initialized = Path(repo["repo_file"]).is_file()
    drift = compute_drift(saved_head, head_full, target_dir) if (saved_head or initialized) else {"status": "none"}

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


def cmd_save(mentor_home: Path, target_dir: str | None, message: str, home_only: bool) -> None:
    try:
        ensure_home(mentor_home)
        payload: dict[str, Any] = {
            "mentor_home": str(mentor_home),
            "competencies_file": str(mentor_home / "competencies.md"),
            "state_file": str(mentor_home / "state.json"),
        }

        should_record_repo = False
        if not home_only:
            should_record_repo = target_dir is not None or bool(git_out(["rev-parse", "--show-toplevel"]))

        if should_record_repo:
            repo, state, unborn_key, target_key = resolve_repo(mentor_home, target_dir)
            repos_dir = mentor_home / "repos"

            if unborn_key and unborn_key != target_key:
                old_file = repos_dir / f"{unborn_key}.md"
                new_file = repos_dir / f"{target_key}.md"
                if old_file.is_file() and not new_file.exists():
                    old_file.rename(new_file)
                state.pop(unborn_key, None)
                repo_key = target_key
                repo_file = new_file
            else:
                repo_key = repo["repo_key"]
                repo_file = Path(repo["repo_file"])

            head_full = git_out(["rev-parse", "--verify", "HEAD"], target_dir)
            state[repo_key] = {"head": head_full}
            write_state(mentor_home / "state.json", state)
            payload.update({
                "repo_key": repo_key,
                "repo_file": str(repo_file),
                "saved_head": head_full,
            })

        status, sha = commit_home(mentor_home, message)
        payload["status"] = status
        if sha:
            payload["sha"] = sha
        emit_json(payload)
    except OSError as exc:
        print(f"Error: cannot save state in {mentor_home}: {exc}", file=sys.stderr)
        sys.exit(1)


def main(argv: list[str]) -> None:
    repo_parent = argparse.ArgumentParser(add_help=False)
    repo_parent.add_argument("--repo", dest="target_dir", default=argparse.SUPPRESS, metavar="PATH", help="Target Git repository path")

    parser = argparse.ArgumentParser(
        prog="catchup-state.py",
        description="Inspect repository drift and save learning state in $MENTOR_HOME (default ~/.mentor).",
    )
    parser.add_argument("--repo", dest="target_dir", default=None, metavar="PATH", help="Target Git repository path")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", parents=[repo_parent], help="Inspect repository state and drift since last save")
    save_parser = sub.add_parser("save", parents=[repo_parent], help="Ensure $MENTOR_HOME, record HEAD in state.json, and commit")
    save_parser.add_argument("--home-only", action="store_true", help="Initialize and commit $MENTOR_HOME without recording a target repo")
    save_parser.add_argument("message", nargs="?", default="")

    args = parser.parse_args(argv)
    mentor_home = Path(os.environ.get("MENTOR_HOME") or Path.home() / ".mentor").expanduser()
    if args.command == "status":
        cmd_status(mentor_home, args.target_dir)
    else:
        cmd_save(mentor_home, args.target_dir, args.message, args.home_only)


if __name__ == "__main__":
    main(sys.argv[1:])
