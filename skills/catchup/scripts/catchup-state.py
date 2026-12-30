#!/usr/bin/env python3
"""Mentor state helper: deterministic repo-key resolution, lazy reconciliation
drift detection (repo-level and thread-level), initialization, and safe
auto-commits inside $MENTOR_HOME (never mutating the target repository).
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import textwrap
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

COMPETENCIES_TEMPLATE = textwrap.dedent("""\
    ---
    updated_at: {today}
    ---

    # General Competencies

    Durable cross-repository technical understanding and mental models. Keep entries concise and evidence-based.

    Solid:

    Developing:

    Learning Goals:
""")


def run_git(args: list[str], cwd: Path | str | None = None, check: bool = False) -> subprocess.CompletedProcess[str]:
    cmd = ["git", *(["-C", str(cwd)] if cwd is not None else []), *args]
    return subprocess.run(cmd, text=True, encoding="utf-8", errors="replace", capture_output=True, check=check)


def git_out(args: list[str], cwd: Path | str | None = None, check: bool = False) -> str:
    res = run_git(args, cwd, check=check)
    return res.stdout.strip() if res.returncode == 0 else ""


def emit(fields: dict[str, Any]) -> None:
    for key, value in fields.items():
        print(f"{key}={value}")


def emit_block(name: str, text: str) -> None:
    print(f"{name}_BEGIN")
    if text:
        sys.stdout.write(text if text.endswith("\n") else f"{text}\n")
    print(f"{name}_END")


def sanitize_slug(text: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", text.lower()).strip("-")


def normalize_remote_url(url: str) -> str:
    if "://" not in url:
        url = "ssh://" + re.sub(r"^((?:[^/@]+@)?[^/:]+):(?![0-9]+(?:/|$))", r"\1/", url)
    parsed = urlsplit(url)
    path = parsed.path.lower().rstrip("/").removesuffix(".git")
    return sanitize_slug(re.sub(r"/+", "--", f"{parsed.hostname or ''}{path}"))


def resolve_repo(mentor_home: Path, target_dir: str | None) -> dict[str, Any]:
    toplevel = git_out(["rev-parse", "--show-toplevel"], target_dir)
    if not toplevel:
        print("Error: not inside a Git repository.", file=sys.stderr)
        sys.exit(1)

    common = Path(git_out(["rev-parse", "--git-common-dir"], target_dir, check=True))
    if not common.is_absolute():
        common = (Path(target_dir) if target_dir else Path.cwd()) / common
    common = common.resolve()
    repo_name = common.parent.name if common.name == ".git" else common.name.removesuffix(".git")
    remote_url = git_out(["remote", "get-url", "origin"], target_dir)

    if remote_url:
        repo_key = normalize_remote_url(remote_url)
    else:
        roots = [ln.strip() for ln in git_out(["rev-list", "--max-parents=0", "HEAD"], target_dir).splitlines() if ln.strip()]
        safe_name = sanitize_slug(repo_name) or "repo"
        repo_key = f"{safe_name}--{roots[-1][:8]}" if roots else f"{safe_name}--unborn"

    repo_dir = mentor_home / "repos" / repo_key
    return {
        "MENTOR_HOME": mentor_home,
        "COMPETENCIES_FILE": mentor_home / "competencies.md",
        "REPO_NAME": repo_name,
        "REPO_KEY": repo_key,
        "REPO_TOPLEVEL": toplevel,
        "REMOTE_URL": remote_url,
        "REPO_DIR": repo_dir,
        "GRAPH_FILE": repo_dir / "graph.md",
        "KNOWLEDGE_FILE": repo_dir / "knowledge.md",
    }


def read_frontmatter_field(file_path: Path, key: str) -> str:
    try:
        lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    if not lines or not re.match(r"^---\s*$", lines[0]):
        return ""
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*:\s*(.*)$")
    for line in lines[1:]:
        if re.match(r"^---\s*$", line):
            break
        if match := pattern.match(line):
            return match.group(1).strip(" \t\r\n\"'")
    return ""


def emit_drift_section(prefix: str, base_sha: str, head_sha: str, target_dir: str | None) -> None:
    if not head_sha:
        emit({f"{prefix}_DRIFT": "none"})
        return
    base_full = git_out(["rev-parse", "--verify", f"{base_sha}^{{commit}}"], target_dir) if base_sha else ""
    if not base_full or base_full == head_sha:
        emit({f"{prefix}_DRIFT": "none" if base_full else "changed"})
        return

    emit({f"{prefix}_DRIFT": "changed"})
    for suffix, git_cmd in (
        ("COMMITS", ["log", "--oneline", "-n", "20", f"{base_full}..{head_sha}"]),
        ("DIFF_STAT", ["diff", "--stat", f"{base_full}..{head_sha}"]),
    ):
        res = run_git(git_cmd, target_dir)
        emit_block(f"{prefix}_{suffix}", res.stdout if res.returncode == 0 else "")


def cmd_status(mentor_home: Path, target_dir: str | None, thread_head: str) -> None:
    repo = resolve_repo(mentor_home, target_dir)
    head_full = git_out(["rev-parse", "--verify", "HEAD"], target_dir)
    head_short = git_out(["rev-parse", "--short", "HEAD"], target_dir, check=True) if head_full else ""
    branch = git_out(["symbolic-ref", "--short", "HEAD"], target_dir) or ("(detached)" if head_full else "(unborn)")

    status_res = run_git(["status", "--short"], target_dir)
    dirty_lines = status_res.stdout.splitlines() if status_res.returncode == 0 else []
    initialized = repo["GRAPH_FILE"].is_file()
    reconciled_head = read_frontmatter_field(repo["GRAPH_FILE"], "reconciled_head") if initialized else ""

    emit({
        **repo,
        "INITIALIZED": "true" if initialized else "false",
        "BRANCH": branch,
        "HEAD": head_full,
        "HEAD_SHORT": head_short,
        "DIRTY": "true" if dirty_lines else "false",
        "RECONCILED_HEAD": reconciled_head,
    })
    if dirty_lines:
        emit_block("DIRTY_FILES", "\n".join(dirty_lines[:30]))
    if initialized:
        emit_drift_section("REPO", reconciled_head, head_full, target_dir)
    else:
        emit({"REPO_DRIFT": "none"})
    if thread_head:
        emit({"THREAD_HEAD": thread_head})
        emit_drift_section("THREAD", thread_head, head_full, target_dir)


def cmd_init(mentor_home: Path, target_dir: str | None) -> None:
    repo = resolve_repo(mentor_home, target_dir)
    repo["REPO_DIR"].mkdir(parents=True, exist_ok=True)
    if not (mentor_home / ".git").is_dir():
        run_git(["init", "-q"], mentor_home, check=True)
    if not repo["COMPETENCIES_FILE"].is_file():
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        repo["COMPETENCIES_FILE"].write_text(COMPETENCIES_TEMPLATE.format(today=today), encoding="utf-8")
    keys = ("MENTOR_HOME", "REPO_KEY", "REPO_DIR", "COMPETENCIES_FILE", "GRAPH_FILE", "KNOWLEDGE_FILE")
    emit({k: repo[k] for k in keys})


def cmd_commit(mentor_home: Path, message: str) -> None:
    if not (mentor_home / ".git").is_dir():
        emit({"MENTOR_COMMIT": "skipped_not_git_repo"})
        return
    if not git_out(["status", "--porcelain"], mentor_home):
        emit({"MENTOR_COMMIT": "noop"})
        return

    run_git(["add", "-A"], mentor_home, check=True)
    git_args = [
        *(["-c", "user.name=Mentor"] if run_git(["config", "user.name"], mentor_home).returncode else []),
        *(["-c", "user.email=mentor@local"] if run_git(["config", "user.email"], mentor_home).returncode else []),
    ]
    run_git([*git_args, "commit", "-q", "-m", message or "mentor: update learning state"], mentor_home, check=True)
    emit({"MENTOR_COMMIT": "committed", "MENTOR_COMMIT_SHA": git_out(["rev-parse", "--short", "HEAD"], mentor_home, check=True)})


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(
        prog="catchup-state.py",
        description="Manage repository drift and learning state (override location with MENTOR_HOME, default ~/.mentor).",
    )
    parser.add_argument("--repo", dest="target_dir", metavar="PATH", help="Target Git repository path")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Inspect repository and drift state").add_argument("thread_head", nargs="?", default="")
    sub.add_parser("init", help="Initialize $MENTOR_HOME and repo state directory")
    sub.add_parser("commit", help="Auto-commit changes inside $MENTOR_HOME").add_argument("message", nargs="?", default="")

    args = parser.parse_args(argv)
    mentor_home = Path(os.environ.get("MENTOR_HOME") or Path.home() / ".mentor")
    if args.command == "status":
        cmd_status(mentor_home, args.target_dir, args.thread_head)
    elif args.command == "init":
        cmd_init(mentor_home, args.target_dir)
    else:
        cmd_commit(mentor_home, args.message)


if __name__ == "__main__":
    main(sys.argv[1:])
