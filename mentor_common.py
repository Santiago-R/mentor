"""Shared stdlib-only helpers for Mentor scripts."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

UNSAFE_NAME_CHARS = set('<>:"/\\|?*')


def safe_repo_name(name: str) -> str:
    cleaned = "".join("-" if (c in UNSAFE_NAME_CHARS or ord(c) < 32) else c for c in name)
    return cleaned.strip(" .") or "repo"


def mentor_home() -> Path:
    return Path(os.environ.get("MENTOR_HOME") or Path.home() / ".mentor").expanduser()


def cache_root() -> Path:
    override = os.environ.get("MENTOR_CACHE_DIR")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "mentor"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "mentor"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "mentor"


def write_bytes_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent,
            prefix=f".{path.stem}-",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            fh.write(data)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


def write_json_atomic(path: Path, data: Any, *, sort_keys: bool = False) -> None:
    payload = (json.dumps(data, indent=2, sort_keys=sort_keys) + "\n").encode("utf-8")
    write_bytes_atomic(path, payload)


def run_git(
    args: list[str],
    cwd: Path | str | None = None,
    *,
    check: bool = False,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    cmd = ["git", *(["-C", str(cwd)] if cwd is not None else []), *args]
    res = subprocess.run(
        cmd,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if check and res.returncode != 0:
        detail = res.stderr.strip() or res.stdout.strip() or f"git {' '.join(args)} failed (exit {res.returncode})"
        print(f"Error: {detail}", file=sys.stderr)
        sys.exit(res.returncode)
    return res


def git_out(
    args: list[str],
    cwd: Path | str | None = None,
    *,
    check: bool = False,
    timeout: float | None = None,
) -> str:
    res = run_git(args, cwd, check=check, timeout=timeout)
    return res.stdout.strip() if res.returncode == 0 else ""


def repo_identity(target_dir: Path | str | None = None) -> dict[str, Any] | None:
    try:
        rev = run_git(["rev-parse", "--show-toplevel", "--git-common-dir"], target_dir, timeout=5)
        lines = rev.stdout.splitlines() if rev.returncode == 0 else []
        if len(lines) < 2 or not lines[0].strip():
            return None

        toplevel = lines[0].strip()
        common = Path(lines[1].strip())
        if not common.is_absolute():
            common = (Path(target_dir) if target_dir is not None else Path.cwd()) / common
        common = common.resolve()
        canonical_dir = common.parent if common.name == ".git" else common
        repo_name = canonical_dir.name if common.name == ".git" else canonical_dir.name.removesuffix(".git")
        safe_name = safe_repo_name(repo_name)
        path_id = hashlib.sha256(str(canonical_dir).encode("utf-8")).hexdigest()[:8]

        roots = sorted(
            ln.strip()
            for ln in git_out(["rev-list", "--max-parents=0", "HEAD"], target_dir, timeout=5).splitlines()
            if ln.strip()
        )
    except (OSError, subprocess.SubprocessError):
        return None
    root_short = roots[0][:8] if roots else ""
    return {
        "toplevel": toplevel,
        "canonical_dir": canonical_dir,
        "repo_name": repo_name,
        "safe_name": safe_name,
        "path_id": path_id,
        "root_short": root_short,
    }
