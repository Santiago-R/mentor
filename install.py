#!/usr/bin/env python3
"""Install or uninstall the global Mentor skills (/lesson, /mentor) via symlinks."""

from __future__ import annotations

import argparse
import hashlib
import json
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
VENV_DIR = REPO_ROOT / ".venv"
REPOPIN_DIR = REPO_ROOT / "packages" / "repopin"
VENDOR_DIR = SKILLS_ROOT / "lesson" / "scripts" / "workspace" / "vendor"
VENDOR_MANIFEST = SKILLS_ROOT / "lesson" / "scripts" / "workspace" / "vendor-manifest.json"
SKILL_DEPS: dict[str, tuple[str, ...]] = {"mentor": ("lesson",)}


class InstallError(RuntimeError):
    """Raised when installation setup fails."""


def load_vendor_assets() -> list[tuple[str, str, str]]:
    try:
        entries = json.loads(VENDOR_MANIFEST.read_text(encoding="utf-8"))
        if not isinstance(entries, list):
            raise TypeError("manifest root must be a JSON array")
        assets: list[tuple[str, str, str]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                raise TypeError("manifest entry must be an object")
            filename = entry["file"]
            url = entry["url"]
            sha = entry["sha256"]
            if (
                not isinstance(filename, str)
                or not filename
                or Path(filename).name != filename
                or filename in {".", ".."}
            ):
                raise ValueError(f"invalid vendor filename: {filename!r}")
            if not isinstance(url, str) or not url or not isinstance(sha, str) or not sha:
                raise ValueError(f"invalid url/sha256 for {filename!r}")
            assets.append((filename, url, sha))
        return assets
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise InstallError(f"cannot read vendor manifest {VENDOR_MANIFEST}: {exc}") from exc


def discover_targets(custom: list[str], home: Path) -> list[Path]:
    if custom:
        candidates = [Path(t).expanduser() for t in custom]
    else:
        candidates = [home / ".agents" / "skills"]
        claude_env = os.environ.get("CLAUDE_CONFIG_DIR")
        claude_dir = Path(claude_env).expanduser() if claude_env else home / ".claude"
        if claude_dir.is_dir():
            candidates.append(claude_dir / "skills")
        gemini_config = home / ".gemini" / "config"
        if gemini_config.is_dir():
            candidates.append(gemini_config / "skills")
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
        raise InstallError(f"unknown skill(s): {', '.join(missing)} (available: {', '.join(available)})")
    ordered: list[str] = []
    for name in selected:
        if name not in ordered:
            ordered.append(name)
        if expand_deps:
            added = [dep for dep in SKILL_DEPS.get(name, ()) if dep not in ordered]
            missing_deps = [dep for dep in added if dep not in available]
            if missing_deps:
                raise InstallError(f"missing required sibling skill(s) for {name}: {', '.join(missing_deps)}")
            if added:
                print(f"Including required sibling skill(s) for {name}: {', '.join(added)}")
                ordered.extend(added)
    return [available[name] for name in ordered]


def ensure_venv() -> None:
    if not shutil.which("uv"):
        raise InstallError("uv is required. Install uv from https://docs.astral.sh/uv/ and re-run.")
    print(f"Syncing Python environment at {VENV_DIR} with uv...")
    try:
        subprocess.run(["uv", "sync", "--project", str(REPO_ROOT), "--frozen", "--no-dev"], check=True)
    except (subprocess.CalledProcessError, OSError) as exc:
        raise InstallError(f"uv sync failed: {exc}") from exc


def ensure_repopin_tool() -> None:
    if not shutil.which("uv"):
        raise InstallError("uv is required. Install uv from https://docs.astral.sh/uv/ and re-run.")
    print(f"Installing repopin CLI from {REPOPIN_DIR} with uv tool...")
    try:
        subprocess.run(["uv", "tool", "install", "--editable", "--force", str(REPOPIN_DIR)], check=True)
    except (subprocess.CalledProcessError, OSError) as exc:
        raise InstallError(f"uv tool install repopin failed: {exc}") from exc


def ensure_vendor_assets() -> None:
    assets = load_vendor_assets()
    VENDOR_DIR.mkdir(parents=True, exist_ok=True)
    expected_names = {filename for filename, _, _ in assets}
    for filename, url, expected_sha in assets:
        dest = VENDOR_DIR / filename
        if dest.is_file() and hashlib.sha256(dest.read_bytes()).hexdigest() == expected_sha:
            continue
        print(f"Downloading {filename}...")
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                data = resp.read()
        except (urllib.error.URLError, OSError) as exc:
            raise InstallError(f"failed to download {filename} from {url}: {exc}") from exc
        actual_sha = hashlib.sha256(data).hexdigest()
        if actual_sha != expected_sha:
            raise InstallError(f"SHA-256 mismatch for {filename} (expected {expected_sha}, got {actual_sha})")
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=VENDOR_DIR, prefix=f".{filename}-", suffix=".tmp", delete=False) as fh:
                tmp_path = Path(fh.name)
                fh.write(data)
            if dest.is_dir() and not dest.is_symlink():
                shutil.rmtree(dest)
            os.replace(tmp_path, dest)
        except OSError as exc:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
            raise InstallError(f"failed to write {dest}: {exc}") from exc

    for entry in VENDOR_DIR.iterdir():
        if entry.name not in expected_names:
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry)
            else:
                entry.unlink(missing_ok=True)


def points_to_src(dest: Path, src: Path) -> bool:
    if not dest.is_symlink():
        return False
    try:
        return dest.resolve() == src.resolve()
    except OSError:
        return False


def points_into_skills_root(dest: Path) -> bool:
    if not dest.is_symlink():
        return False
    try:
        root = SKILLS_ROOT.resolve()
        resolved = (dest.parent / Path(os.readlink(dest))).resolve(strict=False)
        return resolved != root and resolved.is_relative_to(root)
    except OSError:
        return False


def prune_stale_links(target_dir: Path) -> bool:
    if not target_dir.is_dir():
        return True
    ok = True
    for entry in sorted(target_dir.iterdir()):
        if points_into_skills_root(entry) and not entry.exists():
            try:
                entry.unlink()
                print(f"Pruned stale link: {entry}")
            except OSError as exc:
                print(f"Error: could not prune stale link {entry}: {exc}", file=sys.stderr)
                ok = False
    return ok


def install_one(target_dir: Path, src: Path, force: bool) -> bool:
    dest = target_dir / src.name
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        if dest.is_symlink():
            if points_to_src(dest, src):
                print(f"Already linked: {dest} -> {src}")
                return True
            if not force:
                print(f"Error: {dest} points to {os.readlink(dest)} (re-run with --force to replace).", file=sys.stderr)
                return False
            dest.unlink()
        elif dest.exists():
            print(f"Error: {dest} already exists as a regular file or directory; refusing to overwrite.", file=sys.stderr)
            return False
        os.symlink(src, dest, target_is_directory=True)
        print(f"Linked: {dest} -> {src}")
        return True
    except OSError as exc:
        print(f"Error: could not link {dest} -> {src}: {exc}", file=sys.stderr)
        return False


def uninstall_one(target_dir: Path, src: Path, force: bool) -> bool:
    dest = target_dir / src.name
    try:
        if dest.is_symlink():
            if points_to_src(dest, src) or force:
                dest.unlink()
                print(f"Removed: {dest}")
            else:
                print(f"Skipped: {dest} points elsewhere ({os.readlink(dest)})")
        elif dest.exists():
            print(f"Skipped: {dest} is not a symlink")
        else:
            print(f"Not installed: {dest}")
        return True
    except OSError as exc:
        print(f"Error: could not remove {dest}: {exc}", file=sys.stderr)
        return False


def warn_broken_dependents(target_dir: Path, removed_names: set[str]) -> None:
    for parent, deps in SKILL_DEPS.items():
        parent_dest = target_dir / parent
        if not (parent_dest.exists() or parent_dest.is_symlink()):
            continue
        for dep in deps:
            dep_dest = target_dir / dep
            if dep in removed_names and not (dep_dest.exists() or dep_dest.is_symlink()):
                print(
                    f"Warning: removed {dep} in {target_dir}, which is required by installed {parent} skill.",
                    file=sys.stderr,
                )


def main(argv: list[str]) -> int:
    epilog = "Default targets: ~/.agents/skills, plus $CLAUDE_CONFIG_DIR/skills (~/.claude/skills) and ~/.gemini/config/skills when present."
    parser = argparse.ArgumentParser(prog="install.py", description=__doc__, epilog=epilog)
    parser.add_argument("--target", dest="targets", action="append", default=[], metavar="DIR", help="Install/uninstall into a specific skills directory (repeatable).")
    parser.add_argument("--skill", dest="skills", action="append", default=[], metavar="NAME", help="Install/uninstall specific skill(s) only (repeatable; default: all).")
    parser.add_argument("--force", action="store_true", help="Replace an existing skill symlink pointing elsewhere.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--setup-only", action="store_true", help="Install Python .venv, repopin CLI, and verified frontend vendor assets without linking skills.")
    mode.add_argument("--uninstall", action="store_true", help="Remove installed skill symlinks pointing to this repository.")
    args = parser.parse_args(argv)

    if args.setup_only and (args.targets or args.skills):
        parser.error("--setup-only cannot be combined with --target or --skill.")

    home = Path.home()

    try:
        skill_srcs: list[Path] = []
        if not args.setup_only:
            skill_srcs = discover_skills(args.skills, expand_deps=not args.uninstall)
            if not skill_srcs:
                raise InstallError(f"no skills found under {SKILLS_ROOT}")

        selected_names = {p.name for p in skill_srcs}

        if not args.uninstall:
            ensure_venv()
            ensure_repopin_tool()
            ensure_vendor_assets()

        if args.setup_only:
            return 0

        targets = discover_targets(args.targets, home)
        action = uninstall_one if args.uninstall else install_one
        ok = True
        for target in targets:
            results = [action(target, src, args.force) for src in skill_srcs]
            ok = ok and all(results)
            if not args.uninstall or not args.skills:
                ok = prune_stale_links(target) and ok
            if args.uninstall:
                warn_broken_dependents(target, selected_names)
        return 0 if ok else 1
    except InstallError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
