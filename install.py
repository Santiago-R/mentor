#!/usr/bin/env python3
"""Install or uninstall the global Mentor skills (/lesson, /catchup, /mentor) via symlinks."""

from __future__ import annotations

import argparse
import os
import runpy
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

SKILLS_ROOT = Path(__file__).resolve().parent / "skills"
STATE_SCRIPT = SKILLS_ROOT / "catchup" / "scripts" / "catchup-state.py"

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


def discover_skills(selected: list[str]) -> list[Path]:
    available = {p.name: p for p in sorted(SKILLS_ROOT.iterdir()) if p.is_dir() and (p / "SKILL.md").is_file()}
    if not selected:
        return list(available.values())
    missing = [name for name in selected if name not in available]
    if missing:
        print(f"Error: unknown skill(s): {', '.join(missing)} (available: {', '.join(available)})", file=sys.stderr)
        sys.exit(1)
    return [available[name] for name in selected]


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
    dest = target_dir / src.name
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
    dest = target_dir / src.name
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
    parser.add_argument("--skill", dest="skills", action="append", default=[], metavar="NAME", help="Install/uninstall specific skill(s) only (repeatable; default: all).")
    parser.add_argument("--init-home", action="store_true", help="Initialize $MENTOR_HOME (default: ~/.mentor) as a Git repo with competencies.md.")
    parser.add_argument("--force", action="store_true", help="Replace an existing skill symlink pointing elsewhere.")
    parser.add_argument("--uninstall", action="store_true", help="Remove installed skill symlinks pointing to this repository.")
    args = parser.parse_args(argv)

    skill_srcs = discover_skills(args.skills)
    if not skill_srcs:
        print(f"Error: no skills found under {SKILLS_ROOT}", file=sys.stderr)
        return 1

    home = Path.home()
    mentor_home = Path(os.environ.get("MENTOR_HOME") or home / ".mentor")
    action = uninstall_one if args.uninstall else install_one
    targets = discover_targets(args.targets, home)
    ok = all([action(target, src, args.force) for target in targets for src in skill_srcs])
    if not args.uninstall and args.init_home:
        init_mentor_home(mentor_home)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
