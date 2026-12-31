#!/usr/bin/env python3
"""Install or uninstall the global Mentor skills (/lesson, /catchup, /mentor) via symlinks."""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
SKILLS_ROOT = REPO_ROOT / "skills"
STATE_SCRIPT = SKILLS_ROOT / "catchup" / "scripts" / "catchup-state.py"
VENDOR_DIR = SKILLS_ROOT / "lesson" / "scripts" / "workspace" / "vendor"
SKILL_DEPS: dict[str, tuple[str, ...]] = {"mentor": ("catchup", "lesson")}

VENDOR_ASSETS = (
    (
        "diff2html.min.css",
        "https://cdn.jsdelivr.net/npm/diff2html@3.8.34/bundles/css/diff2html.min.css",
        "1ef9da449d2372613223d55e863e79f90f8775be46b3772acee4eed6fb5b0d9e",
    ),
    (
        "diff2html-ui.min.js",
        "https://cdn.jsdelivr.net/npm/diff2html@3.8.34/bundles/js/diff2html-ui.min.js",
        "7cd9a13070541b50f8d8a44259e8dc1dc31f9ad946181e9153afb2bcb4f13a91",
    ),
    (
        "hljs-dark.min.css",
        "https://cdn.jsdelivr.net/npm/highlight.js@11.11.1/styles/github-dark.min.css",
        "9f208d022102b1d0c7aebfecd8e42ca7997d5de636649d2b31ea63093d809019",
    ),
    (
        "hljs-light.min.css",
        "https://cdn.jsdelivr.net/npm/highlight.js@11.11.1/styles/github.min.css",
        "3a9a5def8b9c311e5ae43abde85c63133185eed4f0d9f67fea4b00a8308cf066",
    ),
)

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
    candidates = (
        [Path(t).expanduser() for t in custom]
        if custom
        else [home / dst for probe, dst in HARNESSES if (home / probe).is_dir()] or [home / ".agents/skills"]
    )
    seen: set[Path] = set()
    deduped: list[Path] = []
    for path in candidates:
        key = path.resolve()
        if key not in seen:
            seen.add(key)
            deduped.append(path)
    return deduped


def discover_skills(selected: list[str], expand_deps: bool = True) -> list[Path]:
    available = {p.name: p for p in sorted(SKILLS_ROOT.iterdir()) if p.is_dir() and (p / "SKILL.md").is_file()}
    if not selected:
        return list(available.values())
    missing = [name for name in selected if name not in available]
    if missing:
        print(f"Error: unknown skill(s): {', '.join(missing)} (available: {', '.join(available)})", file=sys.stderr)
        sys.exit(1)
    ordered: list[str] = []
    for name in selected:
        if name not in ordered:
            ordered.append(name)
        if expand_deps:
            added = [dep for dep in SKILL_DEPS.get(name, ()) if dep not in ordered]
            missing_deps = [dep for dep in added if dep not in available]
            if missing_deps:
                print(f"Error: missing required sibling skill(s) for {name}: {', '.join(missing_deps)}", file=sys.stderr)
                sys.exit(1)
            if added:
                print(f"Including required sibling skill(s) for {name}: {', '.join(added)}")
                ordered.extend(added)
    return [available[name] for name in ordered]


def ensure_venv() -> None:
    if not shutil.which("uv"):
        print("Error: uv is required. Install uv from https://docs.astral.sh/uv/ and re-run.", file=sys.stderr)
        sys.exit(1)
    print(f"Syncing Python environment at {REPO_ROOT / '.venv'} with uv...")
    subprocess.run(["uv", "sync", "--project", str(REPO_ROOT), "--frozen", "--no-dev"], check=True)


def ensure_vendor_assets() -> None:
    VENDOR_DIR.mkdir(parents=True, exist_ok=True)
    expected_names = {filename for filename, _, _ in VENDOR_ASSETS}
    for filename, url, expected_sha in VENDOR_ASSETS:
        dest = VENDOR_DIR / filename
        if dest.is_file() and hashlib.sha256(dest.read_bytes()).hexdigest() == expected_sha:
            continue
        print(f"Downloading {filename}...")
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                data = resp.read()
        except (urllib.error.URLError, OSError) as exc:
            print(f"Error: failed to download {filename} from {url}: {exc}", file=sys.stderr)
            sys.exit(1)
        actual_sha = hashlib.sha256(data).hexdigest()
        if actual_sha != expected_sha:
            print(
                f"Error: SHA-256 mismatch for {filename} (expected {expected_sha}, got {actual_sha})",
                file=sys.stderr,
            )
            sys.exit(1)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=VENDOR_DIR, prefix=f".{filename}-", suffix=".tmp", delete=False) as fh:
                tmp_path = Path(fh.name)
                fh.write(data)
            os.replace(tmp_path, dest)
        except OSError as exc:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
            print(f"Error: failed to write {dest}: {exc}", file=sys.stderr)
            sys.exit(1)

    for entry in VENDOR_DIR.iterdir():
        if entry.name not in expected_names:
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry)
            else:
                entry.unlink(missing_ok=True)


def init_mentor_home(mentor_home: Path) -> None:
    env = {**os.environ, "MENTOR_HOME": str(mentor_home)}
    subprocess.run([sys.executable, str(STATE_SCRIPT), "init"], env=env, check=True)


def read_link(path: Path) -> str | None:
    return os.readlink(path) if path.is_symlink() else None


def points_to_src(dest: Path, existing: str, src: Path) -> bool:
    if os.name == "nt":
        normalized = f"\\\\{existing[8:]}" if existing.startswith("\\\\?\\UNC\\") else existing.removeprefix("\\\\?\\")
    else:
        normalized = existing
    try:
        src_resolved = src.resolve()
        candidate = Path(normalized)
        if candidate.is_absolute():
            return candidate.resolve() == src_resolved
        return (dest.parent / candidate).resolve() == src_resolved
    except OSError:
        return False


def install_one(target_dir: Path, src: Path, force: bool) -> bool:
    dest = target_dir / src.name
    target_dir.mkdir(parents=True, exist_ok=True)
    existing = read_link(dest)
    if existing is not None:
        if points_to_src(dest, existing, src):
            print(f"Already linked: {dest} -> {src}")
            return True
        if not force:
            print(f"Error: {dest} points to {existing} (re-run with --force to replace).", file=sys.stderr)
            return False
        dest.unlink()
    elif dest.exists():
        print(f"Error: {dest} already exists as a regular file or directory; refusing to overwrite.", file=sys.stderr)
        return False
    os.symlink(src, dest, target_is_directory=True)
    print(f"Linked: {dest} -> {src}")
    return True


def uninstall_one(target_dir: Path, src: Path, force: bool) -> bool:
    dest = target_dir / src.name
    existing = read_link(dest)
    if existing is not None:
        if points_to_src(dest, existing, src) or force:
            dest.unlink()
            print(f"Removed: {dest}")
        else:
            print(f"Skipped: {dest} points elsewhere ({existing})")
    elif dest.exists():
        print(f"Skipped: {dest} is not a symlink")
    else:
        print(f"Not installed: {dest}")
    return True


def warn_broken_dependents(target_dir: Path, removed_names: set[str]) -> None:
    for parent, deps in SKILL_DEPS.items():
        parent_dest = target_dir / parent
        if not (parent_dest.exists() or read_link(parent_dest) is not None):
            continue
        for dep in deps:
            if dep in removed_names and not ((target_dir / dep).exists() or read_link(target_dir / dep) is not None):
                print(
                    f"Warning: removed {dep} in {target_dir}, which is required by installed {parent} skill.",
                    file=sys.stderr,
                )


def main(argv: list[str]) -> int:
    epilog = "Detected harnesses: " + ", ".join(f"~/{dst}" for _, dst in HARNESSES)
    parser = argparse.ArgumentParser(prog="install.py", description=__doc__, epilog=epilog)
    parser.add_argument("--target", dest="targets", action="append", default=[], metavar="DIR", help="Install/uninstall into a specific skills directory (repeatable).")
    parser.add_argument("--skill", dest="skills", action="append", default=[], metavar="NAME", help="Install/uninstall specific skill(s) only (repeatable; default: all).")
    parser.add_argument("--setup-only", action="store_true", help="Install Python .venv, verified frontend vendor assets, and initialize $MENTOR_HOME without linking skills.")
    parser.add_argument("--force", action="store_true", help="Replace an existing skill symlink pointing elsewhere.")
    parser.add_argument("--uninstall", action="store_true", help="Remove installed skill symlinks pointing to this repository.")
    args = parser.parse_args(argv)

    home = Path.home()
    mentor_home = Path(os.environ.get("MENTOR_HOME") or home / ".mentor").expanduser()

    skill_srcs: list[Path] = []
    if not args.setup_only:
        skill_srcs = discover_skills(args.skills, expand_deps=not args.uninstall)
        if not skill_srcs:
            print(f"Error: no skills found under {SKILLS_ROOT}", file=sys.stderr)
            return 1

    selected_names = {p.name for p in skill_srcs}
    needs_lesson_assets = args.setup_only or "lesson" in selected_names
    needs_home_init = args.setup_only or "catchup" in selected_names

    if not args.uninstall:
        ensure_venv()
        if needs_lesson_assets:
            ensure_vendor_assets()

    if args.setup_only:
        init_mentor_home(mentor_home)
        return 0

    targets = discover_targets(args.targets, home)
    action = uninstall_one if args.uninstall else install_one
    ok = True
    for target in targets:
        target_ok = all(action(target, src, args.force) for src in skill_srcs)
        ok = ok and target_ok
        if args.uninstall:
            warn_broken_dependents(target, selected_names)

    if not args.uninstall and ok and needs_home_init:
        init_mentor_home(mentor_home)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
