#!/usr/bin/env python3
"""Install or uninstall the global Mentor skill via symlinks to skills/mentor."""

from __future__ import annotations

import argparse
import os
import runpy
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

SKILL_NAME = "mentor"
SKILL_SRC = Path(__file__).resolve().parent / "skills" / SKILL_NAME
STATE_SCRIPT = SKILL_SRC / "scripts" / "mentor-state.py"

HARNESSES = (
    (".agents", ".agents/skills"),
    (".claude", ".claude/skills"),
    (".codex", ".codex/skills"),
    (".gemini", ".gemini/config/skills"),
    (".gemini/skills", ".gemini/skills"),
    (".config/opencode", ".config/opencode/skills"),
    (".pi", ".pi/agent/skills"),
    (".cursor", ".cursor/skills"),
)


def discover_targets(custom: list[str], home: Path) -> list[Path]:
    if custom:
        return [Path(t) for t in custom]
    return [home / dst for probe, dst in HARNESSES if (home / probe).is_dir()] or [home / ".agents/skills"]


def init_mentor_home(mentor_home: Path) -> None:
    (mentor_home / "repos").mkdir(parents=True, exist_ok=True)
    if not (mentor_home / ".git").is_dir():
        subprocess.run(["git", "-C", str(mentor_home), "init", "-q"], check=True)
        print(f"Initialized Git repo at {mentor_home}")
    comp_file = mentor_home / "competencies.md"
    if not comp_file.is_file():
        template = str(runpy.run_path(str(STATE_SCRIPT))["COMPETENCIES_TEMPLATE"])
        comp_file.write_text(template.format(today=datetime.now(timezone.utc).strftime("%Y-%m-%d")), encoding="utf-8")
        print(f"Created {comp_file}")


def read_link(path: Path) -> str | None:
    if path.is_symlink() or (hasattr(os.path, "isjunction") and os.path.isjunction(path)):
        return os.readlink(path)
    return None


def points_to_src(existing: str, src: Path) -> bool:
    return existing == str(src) or (os.name == "nt" and Path(existing.removeprefix("\\\\?\\")) == src)


def remove_link(dest: Path) -> None:
    dest.rmdir() if (os.name == "nt" and dest.is_dir()) else dest.unlink()


def install_one(target_dir: Path, src: Path, force: bool) -> bool:
    dest = target_dir / SKILL_NAME
    target_dir.mkdir(parents=True, exist_ok=True)
    existing = read_link(dest)
    if existing is not None:
        if points_to_src(existing, src):
            print(f"Already linked: {dest} -> {src}")
            return True
        if not force:
            print(f"Error: {dest} points to {existing} (re-run with --force to replace).", file=sys.stderr)
            return False
        remove_link(dest)
    elif dest.exists():
        print(f"Error: {dest} already exists as a regular file or directory; refusing to overwrite.", file=sys.stderr)
        return False
    try:
        os.symlink(src, dest, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        subprocess.run(["cmd", "/c", "mklink", "/J", str(dest), str(src)], check=True, capture_output=True)
    print(f"Linked: {dest} -> {src}")
    return True


def uninstall_one(target_dir: Path, src: Path, force: bool) -> bool:
    dest = target_dir / SKILL_NAME
    existing = read_link(dest)
    if existing is not None:
        if points_to_src(existing, src) or force:
            remove_link(dest)
            print(f"Removed: {dest}")
        else:
            print(f"Skipped: {dest} points elsewhere ({existing})")
    elif dest.exists():
        print(f"Skipped: {dest} is not a symlink")
    else:
        print(f"Not installed: {dest}")
    return True


def main(argv: list[str]) -> int:
    epilog = "Detected harnesses: " + ", ".join(f"~/{dst}" for _, dst in HARNESSES)
    parser = argparse.ArgumentParser(prog="install.py", description=__doc__, epilog=epilog)
    parser.add_argument("--target", dest="targets", action="append", default=[], metavar="DIR", help="Install/uninstall into a specific skills directory (repeatable).")
    parser.add_argument("--init-home", action="store_true", help="Initialize $MENTOR_HOME (default: ~/.mentor) as a Git repo with competencies.md.")
    parser.add_argument("--force", action="store_true", help="Replace an existing mentor symlink pointing elsewhere.")
    parser.add_argument("--uninstall", action="store_true", help="Remove installed mentor symlinks pointing to this repository.")
    args = parser.parse_args(argv)

    if not (SKILL_SRC / "SKILL.md").is_file():
        print(f"Error: skill source not found at {SKILL_SRC / 'SKILL.md'}", file=sys.stderr)
        return 1

    home = Path.home()
    mentor_home = Path(os.environ.get("MENTOR_HOME") or home / ".mentor")
    action = uninstall_one if args.uninstall else install_one
    ok = all([action(t, SKILL_SRC, args.force) for t in discover_targets(args.targets, home)])
    if not args.uninstall and args.init_home:
        init_mentor_home(mentor_home)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
